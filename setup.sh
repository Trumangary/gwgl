#!/bin/bash
# ============================================================
# 公文督办系统 - 一键部署脚本（无网环境适用）
# 用法：bash setup.sh
# ============================================================

set -e  # 遇到错误立即退出

# ============================================================
# 颜色定义
# ============================================================
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
BLUE='\033[0;34m'
NC='\033[0m' # No Color

print_info() { echo -e "${BLUE}ℹ️ $1${NC}"; }
print_ok() { echo -e "${GREEN}✅ $1${NC}"; }
print_warn() { echo -e "${YELLOW}⚠️ $1${NC}"; }
print_error() { echo -e "${RED}❌ $1${NC}"; }
print_step() { echo -e "\n${BLUE}========================================${NC}"; echo -e "${BLUE}  $1${NC}"; echo -e "${BLUE}========================================${NC}"; }

# ============================================================
# 检测系统信息
# ============================================================
print_step "检测系统环境"

# 获取当前用户
CURRENT_USER=$(whoami)
print_info "当前用户: $CURRENT_USER"

# 获取芯片架构
ARCH=$(uname -m)
print_info "系统架构: $ARCH"

# 检测操作系统
if [ -f /etc/os-release ]; then
    . /etc/os-release
    print_info "操作系统: $NAME $VERSION"
else
    print_warn "无法检测操作系统类型"
fi

# 获取项目目录
PROJECT_DIR=$(pwd)
print_info "项目目录: $PROJECT_DIR"

# ============================================================
# 检查 Python 环境（如果没有则安装 Miniconda）
# ============================================================
print_step "检查 Python 环境"

if command -v python3 &> /dev/null; then
    PYTHON_VERSION=$(python3 --version)
    print_ok "Python 已安装: $PYTHON_VERSION"
else
    print_warn "未找到 Python，尝试安装 Miniconda..."
    
    # 检查是否有 Miniconda 安装脚本
    if [ -f "python_install/Miniconda3-latest-Linux-${ARCH}.sh" ]; then
        print_info "找到 Miniconda 安装脚本，开始安装..."
        bash "python_install/Miniconda3-latest-Linux-${ARCH}.sh" -b -p "$HOME/miniconda3"
        
        # 配置 conda
        eval "$($HOME/miniconda3/bin/conda shell.bash hook)"
        conda init bash
        
        print_ok "Miniconda 安装完成"
    elif [ -f "python_install/Miniconda3-latest-Linux-x86_64.sh" ]; then
        print_info "找到 Miniconda 安装脚本(x86_64)，开始安装..."
        bash "python_install/Miniconda3-latest-Linux-x86_64.sh" -b -p "$HOME/miniconda3"
        
        eval "$($HOME/miniconda3/bin/conda shell.bash hook)"
        conda init bash
        
        print_ok "Miniconda 安装完成"
    else
        print_error "未找到 Miniconda 安装脚本，请将 Miniconda 脚本放入 python_install/ 目录"
        print_info "下载地址: https://repo.anaconda.com/miniconda/Miniconda3-latest-Linux-${ARCH}.sh"
        exit 1
    fi
    
    # 重新加载 PATH
    export PATH="$HOME/miniconda3/bin:$PATH"
    
    # 验证
    if command -v python3 &> /dev/null; then
        print_ok "Python 已安装: $(python3 --version)"
    else
        print_error "Python 安装失败，请手动检查"
        exit 1
    fi
fi

# ============================================================
# 创建虚拟环境
# ============================================================
print_step "创建 Python 虚拟环境"

if [ -d "venv" ]; then
    print_warn "虚拟环境已存在，跳过创建"
else
    print_info "正在创建虚拟环境..."
    python3 -m venv venv
    print_ok "虚拟环境创建完成"
fi

# ============================================================
# 激活虚拟环境并安装依赖
# ============================================================
print_step "安装项目依赖"

source venv/bin/activate

# 检查是否有离线依赖包
if [ -d "offline_packages" ] && [ "$(ls -A offline_packages 2>/dev/null)" ]; then
    print_info "使用离线包安装依赖..."
    pip install --no-index --find-links=./offline_packages -r requirements.txt
    print_ok "离线依赖安装完成"
else
    print_error "未找到 offline_packages 目录或目录为空"
    print_info "请先在联网电脑下载依赖包: pip download -r requirements.txt -d offline_packages"
    exit 1
fi

# ============================================================
# 验证依赖安装
# ============================================================
print_step "验证依赖安装"

MISSING_PKGS=""
for pkg in flask waitress openpyxl apscheduler; do
    if ! python -c "import $pkg" &> /dev/null; then
        MISSING_PKGS="$MISSING_PKGS $pkg"
    fi
done

if [ -n "$MISSING_PKGS" ]; then
    print_error "以下依赖安装失败:$MISSING_PKGS"
    exit 1
else
    print_ok "所有依赖已正确安装"
fi

# ============================================================
# 测试运行（可选）
# ============================================================
print_step "测试运行"

print_info "启动测试（3秒后自动停止）..."
timeout 3 python main.py || true

if [ $? -eq 0 ] || [ $? -eq 124 ]; then
    print_ok "测试运行成功（3秒超时正常）"
else
    print_error "测试运行失败，请检查代码"
    exit 1
fi

# ============================================================
# 注册 systemd 服务
# ============================================================
print_step "注册系统服务（systemd）"

SERVICE_NAME="gwgl"
SERVICE_FILE="/etc/systemd/system/${SERVICE_NAME}.service"

# 检查是否已有服务
if systemctl is-active --quiet $SERVICE_NAME; then
    print_warn "服务 $SERVICE_NAME 已在运行，停止并重新注册..."
    sudo systemctl stop $SERVICE_NAME
fi

# 创建服务文件
print_info "创建服务文件: $SERVICE_FILE"

sudo tee $SERVICE_FILE > /dev/null << EOF
[Unit]
Description=公文督办系统
After=network.target

[Service]
Type=simple
User=$CURRENT_USER
WorkingDirectory=$PROJECT_DIR
Environment="PATH=$PROJECT_DIR/venv/bin"
ExecStart=$PROJECT_DIR/venv/bin/python $PROJECT_DIR/main.py
Restart=always
RestartSec=10
StandardOutput=journal
StandardError=journal

[Install]
WantedBy=multi-user.target
EOF

# 重载并启动服务
sudo systemctl daemon-reload
sudo systemctl enable $SERVICE_NAME
sudo systemctl start $SERVICE_NAME

# 检查服务状态
if systemctl is-active --quiet $SERVICE_NAME; then
    print_ok "服务 $SERVICE_NAME 已成功启动"
else
    print_error "服务启动失败，请检查日志"
    sudo journalctl -u $SERVICE_NAME -n 20 --no-pager
    exit 1
fi

# ============================================================
# 显示部署结果
# ============================================================
print_step "🎉 部署完成！"

# 获取服务器 IP
SERVER_IP=$(hostname -I | awk '{print $1}')
if [ -z "$SERVER_IP" ]; then
    SERVER_IP="127.0.0.1"
fi

echo ""
echo -e "${GREEN}✅ 部署成功！${NC}"
echo ""
echo -e "${BLUE}📌 访问地址:${NC}"
echo "   局域网访问: http://$SERVER_IP:5000"
echo "   本机访问:   http://127.0.0.1:5000"
echo ""
echo -e "${BLUE}📌 服务管理命令:${NC}"
echo "   查看状态: sudo systemctl status $SERVICE_NAME"
echo "   重启服务: sudo systemctl restart $SERVICE_NAME"
echo "   停止服务: sudo systemctl stop $SERVICE_NAME"
echo "   查看日志: sudo journalctl -u $SERVICE_NAME -f"
echo ""
echo -e "${BLUE}📌 备份命令:${NC}"
echo "   手动备份: cp $PROJECT_DIR/gongwen.db $PROJECT_DIR/backups/gongwen_\$(date +%Y%m%d_%H%M%S).db"
echo ""
echo -e "${GREEN}系统已投入使用！${NC}"
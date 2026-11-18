#!/bin/bash
# 一键部署脚本（注册 systemd 服务）
# 用法：./deploy.sh

echo "=========================================="
echo "  🚀 公文督办系统 - 一键部署"
echo "=========================================="

# 检查是否以 root 运行
if [ "$EUID" -eq 0 ]; then 
    echo "❌ 请勿以 root 用户运行此脚本"
    echo "   请使用普通用户执行"
    exit 1
fi

# 检查当前目录
if [ ! -f "main.py" ]; then
    echo "❌ 请在项目根目录执行此脚本"
    echo "   当前目录: $(pwd)"
    exit 1
fi

# 获取当前用户和路径
USER_NAME=$(whoami)
PROJECT_DIR=$(pwd)

echo "📌 用户: $USER_NAME"
echo "📌 路径: $PROJECT_DIR"

# 检查虚拟环境
if [ ! -d "$PROJECT_DIR/venv" ]; then
    echo "❌ 未找到虚拟环境，请先执行: ./install_deps.sh"
    exit 1
fi

# 创建 systemd 服务文件
SERVICE_FILE="/tmp/gwgl.service"
cat > $SERVICE_FILE << EOF
[Unit]
Description=公文督办系统
After=network.target

[Service]
Type=simple
User=$USER_NAME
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

echo "📄 systemd 服务文件已创建: $SERVICE_FILE"

# 安装服务
sudo cp $SERVICE_FILE /etc/systemd/system/gwgl.service
sudo systemctl daemon-reload
sudo systemctl enable gwgl
sudo systemctl start gwgl

# 检查状态
echo ""
echo "=========================================="
echo "  ✅ 部署完成"
echo "=========================================="
echo ""
echo "📌 服务状态:"
sudo systemctl status gwgl --no-pager

echo ""
echo "📌 常用命令:"
echo "   sudo systemctl status gwgl    # 查看状态"
echo "   sudo systemctl restart gwgl   # 重启服务"
echo "   sudo journalctl -u gwgl -f    # 查看日志"
echo ""
echo "🌐 访问地址: http://127.0.0.1:5000"
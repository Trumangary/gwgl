#!/bin/bash
# 离线安装 Python 依赖脚本
# 用法：./install_deps.sh

echo "=========================================="
echo "  📦 公文督办系统 - 离线依赖安装"
echo "=========================================="

# 检查是否已有虚拟环境
if [ -d "venv" ]; then
    echo "✅ 虚拟环境已存在"
else
    echo "📌 创建虚拟环境..."
    python3 -m venv venv
fi

# 激活虚拟环境
source venv/bin/activate

# 检查离线依赖包是否存在
if [ -d "offline_packages" ] && [ "$(ls -A offline_packages)" ]; then
    echo "📦 从离线包安装依赖..."
    pip install --no-index --find-links=./offline_packages -r requirements.txt
else
    echo "❌ 未找到离线依赖包目录 offline_packages/"
    echo "   请确保:"
    echo "   1. offline_packages/ 目录存在"
    echo "   2. 目录内包含所有 .whl 文件"
    exit 1
fi

# 验证安装
echo ""
echo "=========================================="
echo "  ✅ 依赖安装完成"
echo "=========================================="
echo ""
echo "📌 下一步："
echo "   python main.py         # 测试运行"
echo "   ./deploy.sh            # 部署为系统服务"
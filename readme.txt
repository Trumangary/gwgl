🚀 使用方法
在服务器上解压项目后，执行一个命令即可：
bash setup.sh
脚本会自动完成：
步骤	说明
1	检测系统环境（用户、架构、目录）
2	如果没有 Python，自动安装 Miniconda
3	创建 Python 虚拟环境
4	从 offline_packages 安装所有依赖
5	验证依赖是否安装成功
6	测试运行 3 秒
7	注册 systemd 服务（开机自启 + 崩溃重启）
8	显示访问地址和管理命令


在 Debian 服务器上执行：

bash
# 1. 进入项目目录
cd /opt/gwgl

# 2. 给脚本执行权限
chmod +x setup.sh

# 3. 执行一键部署
bash setup.sh
🔧 脚本执行过程中会自动完成
步骤	说明
1	检测系统架构
2	检测 Python，如果没有则安装 Miniconda
3	创建虚拟环境 venv/
4	从 offline_packages/ 离线安装所有依赖
5	验证依赖是否正确安装
6	测试运行 3 秒
7	注册 systemd 服务（开机自启 + 崩溃自动重启）
8	显示访问地址和管理命令
⚠️ 可能遇到的问题及解决
问题1：bash setup.sh 提示权限不足
bash
chmod +x setup.sh
bash setup.sh
问题2：提示 offline_packages 为空或找不到
确认目录存在且包含 .whl 文件：

bash
ls -la offline_packages/
问题3：Python 版本不匹配
offline_packages 中的包是针对 Python 3.10 和 3.12 的。Miniconda 最新版自带的 Python 是 3.12 或 3.13，完全兼容。

问题4：systemd 服务注册失败
如果不想注册为 systemd 服务，可以手动运行：

bash
source venv/bin/activate
python main.py
📌 部署后验证
bash
# 查看服务状态
sudo systemctl status gwgl

# 查看实时日志
sudo journalctl -u gwgl -f

# 访问系统
# 在浏览器中输入: http://服务器IP:5000
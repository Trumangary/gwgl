# -*- coding: utf-8 -*-
import os
import sys
import subprocess
from datetime import datetime


def get_log_dir():
    """获取日志目录"""
    if getattr(sys, 'frozen', False):
        base = os.path.dirname(sys.executable)
    else:
        base = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    log_dir = os.path.join(base, 'logs')
    if not os.path.exists(log_dir):
        os.makedirs(log_dir)
    return log_dir


def get_log_file():
    """获取日志文件路径"""
    return os.path.join(get_log_dir(), f'app_{datetime.now().strftime("%Y%m%d")}.log')


def setup_logging():
    """配置日志输出到文件和控制台"""
    import logging
    
    log_file = get_log_file()
    log_dir = get_log_dir()
    
    # 清理30天前的日志
    try:
        for f in os.listdir(log_dir):
            if f.startswith('app_') and f.endswith('.log'):
                filepath = os.path.join(log_dir, f)
                if os.path.getmtime(filepath) < (datetime.now().timestamp() - 30 * 86400):
                    os.remove(filepath)
    except:
        pass
    
    # 配置日志格式
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s - %(levelname)s - %(message)s',
        handlers=[
            logging.FileHandler(log_file, encoding='utf-8'),
            logging.StreamHandler()
        ]
    )
    
    return logging.getLogger(__name__)


def open_log_file():
    """在记事本中打开今天的日志文件"""
    log_file = get_log_file()
    if os.path.exists(log_file):
        subprocess.Popen(['notepad.exe', log_file])
    else:
        with open(log_file, 'w', encoding='utf-8') as f:
            f.write(f'日志文件创建于 {datetime.now().strftime("%Y-%m-%d %H:%M:%S")}\n')
        subprocess.Popen(['notepad.exe', log_file])


def open_log_folder():
    """打开日志文件夹"""
    log_dir = get_log_dir()
    if os.path.exists(log_dir):
        subprocess.Popen(['explorer.exe', log_dir])
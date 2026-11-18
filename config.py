# -*- coding: utf-8 -*-
import os
import sys
import sqlite3

def get_base_path():
    if getattr(sys, 'frozen', False):
        return os.path.dirname(sys.executable)
    else:
        return os.path.dirname(os.path.abspath(__file__))

BASE_DIR = get_base_path()
DB_PATH = os.path.join(BASE_DIR, 'gongwen.db')
UPLOAD_FOLDER = os.path.join(BASE_DIR, 'uploads')
OCR_TEMP_FOLDER = os.path.join(BASE_DIR, 'ocr_temp')

ALLOWED_EXTENSIONS = {'pdf', 'doc', 'docx', 'xls', 'xlsx', 'ppt', 'pptx', 'txt', 'jpg', 'jpeg', 'png', 'gif', 'zip', 'rar', '7z'}
OCR_ALLOWED_EXTENSIONS = {'jpg', 'jpeg', 'png', 'bmp', 'tiff', 'pdf'}

DEFAULT_UNITS = []
DEFAULT_DEPARTMENTS = []

LOG_TABLE_NAME = 'operation_log'
TRAY_ENABLED = True

# ========== IP 白名单（请根据实际科室网络修改） ==========
# 说明：此列表仅作为「白名单被删空时的兜底」使用。
# 日常增删改以数据库 ip_whitelist 表为准，本列表不参与日常校验。
# 兜底只保留服务器本机 127.0.0.1，避免清空后自动恢复整份初始名单。
ALLOWED_IPS = [
    '127.0.0.1',          # 服务器本机（兜底，防止锁死）
]

# 如果系统部署在反向代理（如 nginx）后面，请启用此项
USE_PROXY_FIX = False   # 若使用代理则设为 True
PROXY_FIX_IPS = ['127.0.0.1']  # 信任的代理 IP


def get_allowed_ips():
    """读取 IP 白名单（数据库优先，静态列表兜底）。

    首次访问时用静态 ALLOWED_IPS 初始化 ip_whitelist 表；
    数据库异常时回退到静态列表，避免把自己锁在门外。
    """
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        c.execute("""CREATE TABLE IF NOT EXISTS ip_whitelist (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            ip TEXT UNIQUE NOT NULL,
            remark TEXT DEFAULT '',
            created_at TEXT DEFAULT (datetime('now','localtime'))
        )""")
        c.execute("SELECT COUNT(*) FROM ip_whitelist")
        if c.fetchone()[0] == 0:
            c.executemany("INSERT OR IGNORE INTO ip_whitelist (ip) VALUES (?)",
                          [(ip,) for ip in ALLOWED_IPS])
            conn.commit()
        rows = c.execute("SELECT ip FROM ip_whitelist ORDER BY id").fetchall()
        conn.close()
        ips = [r[0] for r in rows]
        return ips if ips else list(ALLOWED_IPS)
    except Exception:
        return list(ALLOWED_IPS)


# ========== AI 智能提取配置（会议功能） ==========
AI_ENABLED = True

# 硅基流动（SiliconFlow）—— 兼容 OpenAI 协议
# 控制台: https://cloud.siliconflow.cn/
# 密钥页: https://cloud.siliconflow.cn/account/ak
AI_API_URL = 'https://api.siliconflow.cn/v1/chat/completions'
AI_MODEL   = 'Qwen/Qwen2.5-7B-Instruct'

# API Key 优先从环境变量读取
AI_API_KEY = os.environ.get('SILICONFLOW_API_KEY', '')

AI_TIMEOUT = 20                      # AI 请求超时（秒）
AI_NETWORK_CHECK_TIMEOUT = 5         # 网络探测总预算（秒）；逐个地址尝试，单地址 3 秒


# ========== 会议工具：集合词展开配置 ==========

# 具体乡镇列表（顺序即最终输出顺序）
ALL_TOWNS = [
    '示例镇一',
    '示例镇二',
    '示例镇三',
    '示例镇四',
    '示例镇五',
    '示例镇六',
]

# 开发区（仅当出现"各镇区""各镇（区）"这类带"区"的集合词时才追加）
ZONE_UNITS = [
    '开发区',
]

# 触发"只展开为 6 个镇"的集合词（不含"区"含义）
TOWN_TRIGGERS = [
    '各镇', '各乡镇', '各镇政府',
    '各镇街', '各镇办',
    '所有镇', '全部镇', '六镇',
]

# 触发"展开为 6 镇 + 开发区（共 7 个）"的集合词
# ★ 必须比 TOWN_TRIGGERS 更具体，匹配时优先判断
TOWN_ZONE_TRIGGERS = [
    '各镇区', '各镇（区）', '各镇(区)',
    '各乡镇区', '各乡镇（区）', '各乡镇(区)',
    '各镇、区', '各镇和区',
]


# ========== 会议工具：单位别名归并 ==========
# 来源：示例县政府领导分工文件（三定方案通俗版）
# 格式：'通知里写的' → '签到表显示的标准名'
# 用于"一套人马多块牌子"：通知写 A，实际来的是 B
UNIT_ALIAS = {
    # ========== 发改局（挂 7 块牌子） ==========
    '发改': '发改局', '发展和改革': '发改局', '发展和改革局': '发改局',
    '科技': '发改局', '科学技术': '发改局', '科技局': '发改局',
    '工信': '发改局', '工业和信息化': '发改局', '工信局': '发改局',
    '商务': '发改局', '商务局': '发改局',
    '投促': '发改局', '投资促进': '发改局', '招商': '发改局', '招商引资': '发改局',
    '粮食': '发改局', '粮食和物资储备': '发改局',
    '国动': '发改局', '国防动员': '发改局',
    '人防': '发改局', '人民防空': '发改局',

    # ========== 应急管理局（挂地震局） ==========
    '应急': '应急管理局', '应急管理': '应急管理局',
    '地震': '应急管理局', '地震局': '应急管理局',

    # ========== 数政局（挂行政审批局） ==========
    '数政': '数政局', '数据和政务服务': '数政局',
    '大数据': '数政局', '政务服务': '数政局',
    '行政审批': '数政局', '审批局': '数政局',

    # ========== 教育局（挂体育局） ==========
    '教育': '教育局', '教体': '教育局',
    '体育': '教育局', '体育局': '教育局',

    # ========== 文旅局（挂文物局、广电局） ==========
    '文旅': '文旅局', '文化': '文旅局', '文化广电': '文旅局',
    '文广旅': '文旅局', '广电': '文旅局', '广播电视': '文旅局',
    '文物': '文旅局', '文物局': '文旅局', '旅游': '文旅局',

    # ========== 卫健局（挂爱卫办、疾控局） ==========
    '卫健': '卫健局', '卫生': '卫健局', '卫生局': '卫健局',
    '爱卫办': '卫健局', '爱国卫生': '卫健局',
    '疾控': '卫健局', '疾病预防控制': '卫健局', '疾控局': '卫健局',

    # ========== 住建局（挂城管局、园林局） ==========
    '住建': '住建局', '建设': '住建局', '建设局': '住建局',
    '城管': '住建局', '城市管理': '住建局', '综合执法': '住建局',
    '园林': '住建局', '园林局': '住建局',

    # ========== 自然资源和规划局（挂林业局） ==========
    '自然资源': '自然资源和规划局', '规划和自然资源': '自然资源和规划局',
    '规划': '自然资源和规划局', '规划局': '自然资源和规划局',
    '国土': '自然资源和规划局', '国土局': '自然资源和规划局',
    '林业': '自然资源和规划局', '林业局': '自然资源和规划局',

    # ========== 人社局 ==========
    '人社': '人社局', '人力资源': '人社局', '社会保障': '人社局',
    '劳动': '人社局',

    # ========== 农业农村局（挂乡村振兴） ==========
    '农业': '农业农村局', '农业局': '农业农村局',
    '乡村振兴': '农业农村局', '乡村振兴局': '农业农村局',
    '畜牧': '农业农村局', '农机': '农业农村局',
    '现代农业': '农业农村局',

    # ========== 交通局 ==========
    '交通': '交通局', '交通运输': '交通局', '交通运输局': '交通局',
    '公路': '交通局', '运管': '交通局',

    # ========== 水利局 ==========
    '水利': '水利局', '水务': '水利局',

    # ========== 市场局 ==========
    '市场监管': '市场局', '市场监督管理局': '市场局',
    '工商': '市场局', '质监': '市场局',
    '食药监': '市场局', '食品药品': '市场局',

    # ========== 医保局 ==========
    '医保': '医保局', '医疗保障': '医保局',

    # ========== 生态环境局 ==========
    '生态环境': '生态环境局', '环保': '生态环境局', '环保局': '生态环境局',

    # ========== 支油办 ==========
    '支油': '支油办', '支援油田': '支油办',
}

# -*- coding: utf-8 -*-
import sqlite3
from config import DB_PATH, DEFAULT_UNITS, DEFAULT_DEPARTMENTS

def init_db():
    conn = sqlite3.connect(DB_PATH)
    c = conn.cursor()
    
    # ========== 公文追踪台账表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS gongwen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            xuhao INTEGER,
            file_time TEXT,
            laiwen_jiguan TEXT,
            wenhao TEXT,
            file_content TEXT,
            lingdao_pishi TEXT,
            pishi_date TEXT,
            zhuangtai TEXT,
            zeren_bumen TEXT,
            yici_yaozhang TEXT,
            erci_yaozhang TEXT,
            beizhu TEXT,
            attachment_name TEXT,
            attachment_path TEXT,
            source_lingdao_id INTEGER DEFAULT NULL,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # ========== 来文机关表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS laiwen_jiguan (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE
        )
    ''')
    
    # ========== 责任部门表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS zeren_bumen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT UNIQUE
        )
    ''')
    
    # ========== 操作日志表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS operation_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            op_time TEXT,
            op_type TEXT,
            target_id INTEGER,
            target_desc TEXT,
            op_detail TEXT,
            ip_address TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # ========== 系统设置表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS system_settings (
            key TEXT PRIMARY KEY,
            value TEXT
        )
    ''')
    
    # ========== 会议管理表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS meeting (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT,
            time TEXT,
            location TEXT,
            raw_content TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    c.execute('''
        CREATE TABLE IF NOT EXISTS meeting_member (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            meeting_id INTEGER,
            name TEXT,
            type TEXT,
            status TEXT DEFAULT '待确认',
            confirm_time TIMESTAMP,
            FOREIGN KEY (meeting_id) REFERENCES meeting(id) ON DELETE CASCADE
        )
    ''')
    
    # ========== 领导签批台账表（含 sign_type） ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS lingdao_pishi (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            xuhao INTEGER,
            file_time TEXT,
            laiwen_jiguan TEXT,
            wenhao TEXT,
            file_content TEXT,
            lingdao_pishi TEXT,
            pishi_date TEXT,
            gongwen_id INTEGER DEFAULT NULL,
            sign_type TEXT DEFAULT 'paper',
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    
    # 为已有的 lingdao_pishi 表添加 sign_type 列（如果缺失）
    try:
        c.execute("ALTER TABLE lingdao_pishi ADD COLUMN sign_type TEXT DEFAULT 'paper'")
    except sqlite3.OperationalError:
        pass  # 列已存在

    # ========== 科室来文登记表（综合二科：送达即计时） ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS keshi_laiwen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            xuhao INTEGER,
            songda_shijian TEXT NOT NULL,
            laiwen_jiguan TEXT,
            wenhao TEXT,
            file_content TEXT,
            xianshi_tianshu INTEGER DEFAULT 3,
            jishi_fangshi TEXT DEFAULT 'natural',
            daoqi_riqi TEXT,
            zhuangtai TEXT DEFAULT '待办',
            songqian_shijian TEXT,
            pishi_shijian TEXT,
            lingdao_pishi_id INTEGER,
            beizhu TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')
    c.execute('CREATE INDEX IF NOT EXISTS idx_keshi_state_due ON keshi_laiwen (zhuangtai, daoqi_riqi)')
    c.execute('CREATE INDEX IF NOT EXISTS idx_keshi_wenhao ON keshi_laiwen (wenhao)')
    for _k, _v in (('keshi_xianshi_tianshu', '3'), ('keshi_yujing_tiqian', '0'),
                   ('keshi_jishi_fangshi', 'natural'), ('keshi_holidays', '[]')):
        c.execute('INSERT OR IGNORE INTO system_settings (key, value) VALUES (?, ?)', (_k, _v))

    # ========== 周总结表（每周一自动生成上一周汇总） ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS weekly_summary (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            week_start TEXT UNIQUE,
            week_end TEXT,
            stats_json TEXT,
            detail_json TEXT,
            ai_summary TEXT,
            ai_model TEXT,
            ai_status TEXT DEFAULT 'none',
            generated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # ========== 审计台账表（政府投资/采购项目审批登记） ==========
    # 金额统一以「元」存储；界面按「万元」录入与展示
    c.execute('''
        CREATE TABLE IF NOT EXISTS audit_taizhang (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            xuhao INTEGER,
            laiwen_jiguan TEXT,
            shouwen_time TEXT,
            wenhao TEXT,
            audit_type TEXT DEFAULT 'budget',
            shenhe_unit TEXT,
            apply_unit TEXT,
            project_name TEXT,
            gaisuan_amount REAL,
            contract_amount REAL,
            baoshen_amount REAL,
            shenjian_amount REAL,
            shending_amount REAL,
            fund_source TEXT,
            project_content TEXT,
            lingdao_pishi TEXT,
            dengji_time TEXT,
            beizhu TEXT,
            created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
        )
    ''')

    # ========== AI 模型池健康度统计表 ==========
    c.execute('''
        CREATE TABLE IF NOT EXISTS ai_model_stats (
            model TEXT PRIMARY KEY,
            ok_count INTEGER DEFAULT 0,
            fail_count INTEGER DEFAULT 0,
            consec_fail INTEGER DEFAULT 0,
            avg_ms INTEGER DEFAULT 0,
            last_ok REAL,
            last_fail REAL,
            last_error TEXT
        )
    ''')

    # ========== 初始化基础数据（来文机关、责任部门） ==========
    for unit in DEFAULT_UNITS:
        try:
            c.execute('INSERT OR IGNORE INTO laiwen_jiguan (name) VALUES (?)', (unit,))
        except:
            pass
    
    for dept in DEFAULT_DEPARTMENTS:
        try:
            c.execute('INSERT OR IGNORE INTO zeren_bumen (name) VALUES (?)', (dept,))
        except:
            pass
    
    # ========== 序号唯一约束（防重复编号的最终防线）==========
    # 电子签批不使用序号（NULL 不参与唯一性判断）
    try:
        c.execute('''CREATE UNIQUE INDEX IF NOT EXISTS uq_lingdao_paper_xuhao
                     ON lingdao_pishi(xuhao)
                     WHERE sign_type = 'paper' AND xuhao IS NOT NULL''')
        c.execute('''CREATE UNIQUE INDEX IF NOT EXISTS uq_gongwen_xuhao
                     ON gongwen(xuhao)
                     WHERE xuhao IS NOT NULL AND xuhao != '' ''')
        c.execute('''CREATE UNIQUE INDEX IF NOT EXISTS uq_audit_xuhao
                     ON audit_taizhang(xuhao)
                     WHERE xuhao IS NOT NULL AND xuhao != '' ''')
    except sqlite3.IntegrityError as e:
        # 历史数据已存在重复时不阻断启动，仅提示；清理重复后索引会自动建立
        print(f'⚠️ 序号唯一索引创建失败（存在历史重复数据）：{e}')

    conn.commit()
    conn.close()
    print('✅ 数据库初始化完成')
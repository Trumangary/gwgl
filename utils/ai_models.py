# -*- coding: utf-8 -*-
"""
AI 模型池：维护硅基流动免费档中适合文字分析的模型，择优调用。

设计：
  - CURATED_MODELS 是人工筛选的候选清单（限定「擅长文字/信息抽取」的免费模型），
    每项含优先级（越小越优先）与说明；
  - refresh_pool() 调 /v1/models 拉取平台实际可用的模型列表，与候选清单取交集，
    平台下架的自动剔除、候选内新上架的自动纳入；拉取失败时回退静态清单；
  - 健康度统计（成功/失败/平均耗时/连续失败）持久化在 ai_model_stats 表；
  - candidates() 返回按「连续失败次数 → 平均耗时（无数据时按优先级）」排序的
    候选序列，供 ai_helper 依次尝试（故障转移）；
  - 首选模型可由用户在 system_settings 里指定（key = AI_PREFER_KEY）。
"""
import json
import threading
import time

from config import AI_API_URL, AI_API_KEY
from utils.db import get_db

# 用户指定首选模型的 system_settings 键；值为模型 ID 或空（自动择优）
PREFER_KEY = 'ai_preferred_model'

# 候选清单：硅基流动免费档、适合中文文字/信息抽取的模型
# priority 越小越优先；think=True 表示推理型模型，输出可能带 <think> 段，解析前需剥离
CURATED_MODELS = [
    {'id': 'Qwen/Qwen2.5-7B-Instruct',        'priority': 1, 'think': False,
     'desc': '通义千问 2.5 指令版，中文信息抽取稳定，会议提取的原默认模型'},
    {'id': 'Qwen/Qwen3-8B',                   'priority': 2, 'think': False,
     'desc': '通义千问 3 8B，新一代通用指令模型，中文理解好'},
    {'id': 'deepseek-ai/DeepSeek-R1-0528-Qwen3-8B', 'priority': 3, 'think': True,
     'desc': 'DeepSeek R1 0528 蒸馏 8B，推理型，复杂文本更准，但输出带思考链、较慢'},
]

# 平台模型列表缓存
_pool_cache = {'models': None, 'checked_at': 0}
_POOL_TTL = 600  # 秒
_lock = threading.Lock()


# ==================== 健康度统计（DB 持久化） ====================
def _ensure_table(conn):
    conn.execute('''CREATE TABLE IF NOT EXISTS ai_model_stats (
        model TEXT PRIMARY KEY,
        ok_count INTEGER DEFAULT 0,
        fail_count INTEGER DEFAULT 0,
        consec_fail INTEGER DEFAULT 0,
        avg_ms INTEGER DEFAULT 0,
        last_ok REAL,
        last_fail REAL,
        last_error TEXT
    )''')


def record(model, ok, ms=None, error=None):
    """记录一次调用结果：成功次数/失败次数/连续失败/滑动平均耗时。"""
    try:
        conn = get_db()
        _ensure_table(conn)
        c = conn.cursor()
        c.execute('SELECT * FROM ai_model_stats WHERE model = ?', (model,))
        row = c.fetchone()
        cur = dict(row) if row else {}

        if ok:
            ok_n = int(cur.get('ok_count') or 0) + 1
            avg_old = int(cur.get('avg_ms') or 0)
            # 耗时做 8:1 滑动平均，越新权重越大；首次直接取本次
            avg = int(ms) if avg_old == 0 else int(avg_old * 0.8 + ms * 0.2)
            c.execute('''INSERT OR REPLACE INTO ai_model_stats
                         (model, ok_count, fail_count, consec_fail, avg_ms, last_ok, last_fail, last_error)
                         VALUES (?, ?, ?, 0, ?, ?, ?, NULL)''',
                      (model, ok_n, int(cur.get('fail_count') or 0), avg, time.time(),
                       cur.get('last_fail')))
        else:
            fail_n = int(cur.get('fail_count') or 0) + 1
            c.execute('''INSERT OR REPLACE INTO ai_model_stats
                         (model, ok_count, fail_count, consec_fail, avg_ms, last_ok, last_fail, last_error)
                         VALUES (?, ?, ?, ?, ?, ?, ?, ?)''',
                      (model, int(cur.get('ok_count') or 0), fail_n,
                       int(cur.get('consec_fail') or 0) + 1,
                       int(cur.get('avg_ms') or 0), cur.get('last_ok'),
                       time.time(), (error or '')[:200]))
        conn.commit()
        conn.close()
    except Exception as e:
        # 统计失败不影响主流程
        print(f'⚠️ AI 模型统计写入失败: {e}')


def _stats_map():
    try:
        conn = get_db()
        _ensure_table(conn)
        rows = conn.execute('SELECT * FROM ai_model_stats').fetchall()
        conn.close()
        return {r['model']: dict(r) for r in rows}
    except Exception:
        return {}


# ==================== 模型清单 ====================
def get_pool(force=False):
    """返回池内模型（候选清单 ∩ 平台实际提供）。带缓存。"""
    with _lock:
        now = time.time()
        if not force and _pool_cache['models'] is not None \
                and now - _pool_cache['checked_at'] < _POOL_TTL:
            return _pool_cache['models']

        available = None
        try:
            from utils.ai_helper import _get_json
            status, data = _get_json('https://api.siliconflow.cn/v1/models', timeout=10)
            if status == 200:
                body = json.loads(data.decode('utf-8'))
                available = {m.get('id') for m in body.get('data', []) if m.get('id')}
        except Exception as e:
            print(f'⚠️ 拉取模型列表失败，使用静态清单: {e}')

        pool = []
        for m in CURATED_MODELS:
            if available is None or m['id'] in available:
                pool.append(dict(m))
        # available 拉取成功但为空（异常情况）时兜底静态清单
        if not pool:
            pool = [dict(m) for m in CURATED_MODELS]

        _pool_cache['models'] = pool
        _pool_cache['checked_at'] = now
        return pool


def get_preferred():
    """读取用户指定的首选模型；空字符串表示自动择优。"""
    try:
        conn = get_db()
        _ensure_table(conn)
        row = conn.execute('SELECT value FROM system_settings WHERE key = ?', (PREFER_KEY,)).fetchone()
        conn.close()
        return (row['value'] or '').strip() if row else ''
    except Exception:
        return ''


def set_preferred(model):
    """设置首选模型；传空恢复自动择优。"""
    conn = get_db()
    _ensure_table(conn)
    if model:
        conn.execute('INSERT OR REPLACE INTO system_settings (key, value) VALUES (?, ?)',
                     (PREFER_KEY, model))
    else:
        conn.execute('DELETE FROM system_settings WHERE key = ?', (PREFER_KEY,))
    conn.commit()
    conn.close()


def candidates():
    """按健康度排序的候选模型序列（首选模型置顶，其余自动择优）。"""
    pool = get_pool()
    stats = _stats_map()
    prefer = get_preferred()

    def score(m):
        s = stats.get(m['id'])
        if s and (s['ok_count'] or s['fail_count']):
            return (s['consec_fail'] or 0, s['avg_ms'] or 100000)
        return (0, 100000 + m['priority'] * 1000)  # 无数据时按优先级给基准耗时

    ordered = sorted(pool, key=score)
    if prefer:
        hit = [m for m in ordered if m['id'] == prefer]
        rest = [m for m in ordered if m['id'] != prefer]
        # 指定模型连续失败 3 次以上则降级到最后，避免卡死在坏模型上
        ps = stats.get(prefer)
        if hit and ps and (ps['consec_fail'] or 0) >= 3:
            return rest + hit
        return hit + rest
    return ordered

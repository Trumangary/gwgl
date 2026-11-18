# -*- coding: utf-8 -*-
"""
周总结模块：以自然周（周一 00:00 — 下周一 00:00，本地时间）为周期，
汇总督办公文、领导签批、审计台账、会议与系统操作情况。

生成时机：
1. 每周一 00:10 由调度器自动生成上一周总结（含 AI 综述，同步生成）；
2. 用户访问周总结页时自动补齐缺失的历史周（AI 仅对最近一个已完成周异步生成）。

时间口径（与全库一致）：
- 各业务表 created_at 为 UTC（CURRENT_TIMESTAMP），查询时转本地时间；
- operation_log.op_time 为本地时间，直接比较。
"""
import json
import sqlite3
import threading
import traceback
from datetime import date, datetime, timedelta

from config import DB_PATH, AI_TIMEOUT

_gen_lock = threading.Lock()

# ai_status 取值：none=未生成 / pending=生成中 / ok=完成 / failed=失败
TABLE_SQL = '''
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
'''

MAX_DETAIL_ROWS = 200  # 每张明细表最多保留条数
MAX_AI_ITEMS = 15      # AI 输入中每类明细最多列举条数


def ensure_table(conn):
    conn.execute(TABLE_SQL)


def monday_of(d):
    """返回 d 所在周的周一（date）"""
    return d - timedelta(days=d.weekday())


def week_range(week_start):
    """传 date 或 'YYYY-MM-DD'，规范到该周周一，返回 (周一, 下周一) 的 date 元组"""
    if isinstance(week_start, str):
        week_start = date.fromisoformat(week_start)
    ws = monday_of(week_start)
    return ws, ws + timedelta(days=7)


# ==================== 数据采集 ====================

def collect(ws, we):
    """采集 [ws, we) 一周的数据。ws/we 为 date。返回 (stats, details)。"""
    ws_s = ws.strftime('%Y-%m-%d')
    we_s = we.strftime('%Y-%m-%d')
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    try:
        stats = {}
        details = {}

        # ---- 督办公文：本周新增 ----
        rows = c.execute('''
            SELECT id, xuhao, laiwen_jiguan, wenhao, file_content, lingdao_pishi,
                   zhuangtai, zeren_bumen, pishi_date
            FROM gongwen
            WHERE datetime(created_at, 'localtime') >= ? AND datetime(created_at, 'localtime') < ?
            ORDER BY id
        ''', (ws_s, we_s)).fetchall()
        stats['gongwen_new'] = len(rows)
        details['gongwen_new'] = [{
            'xuhao': r['xuhao'], 'jiguan': r['laiwen_jiguan'] or '',
            'wenhao': r['wenhao'] or '',
            'content': (r['file_content'] or '')[:120],
            'pishi': (r['lingdao_pishi'] or '')[:120],
            'status': r['zhuangtai'] or '', 'dept': r['zeren_bumen'] or '',
        } for r in rows[:MAX_DETAIL_ROWS]]

        # ---- 督办公文：本周办结（依据操作日志中的状态变更）----
        rows = c.execute('''
            SELECT target_id, target_desc, MAX(op_time) AS t
            FROM operation_log
            WHERE op_type = '编辑'
              AND op_time >= ? AND op_time < ?
              AND op_detail LIKE '%"zhuangtai": "%→已办结"%'
            GROUP BY target_id
            ORDER BY t
        ''', (ws_s, we_s)).fetchall()
        stats['gongwen_done'] = len(rows)
        details['gongwen_done'] = [{
            'id': r['target_id'], 'desc': r['target_desc'] or '', 'time': r['t'],
        } for r in rows[:MAX_DETAIL_ROWS]]

        # ---- 领导签批：本周新增（分渠道）----
        rows = c.execute('''
            SELECT id, xuhao, laiwen_jiguan, wenhao, file_content, sign_type
            FROM lingdao_pishi
            WHERE datetime(created_at, 'localtime') >= ? AND datetime(created_at, 'localtime') < ?
            ORDER BY id
        ''', (ws_s, we_s)).fetchall()
        paper = [r for r in rows if (r['sign_type'] or 'paper') == 'paper']
        elec = [r for r in rows if (r['sign_type'] or 'paper') != 'paper']
        stats['sign_paper'] = len(paper)
        stats['sign_electronic'] = len(elec)
        stats['sign_new'] = len(rows)
        details['sign'] = [{
            'xuhao': r['xuhao'], 'jiguan': r['laiwen_jiguan'] or '',
            'wenhao': r['wenhao'] or '',
            'content': (r['file_content'] or '')[:120],
            'channel': '纸质' if (r['sign_type'] or 'paper') == 'paper' else '电子',
        } for r in rows[:MAX_DETAIL_ROWS]]

        # ---- 审计台账：本周新增 ----
        rows = c.execute('''
            SELECT id, xuhao, project_name, apply_unit, shenhe_unit, audit_type,
                   gaisuan_amount, contract_amount
            FROM audit_taizhang
            WHERE datetime(created_at, 'localtime') >= ? AND datetime(created_at, 'localtime') < ?
            ORDER BY id
        ''', (ws_s, we_s)).fetchall()
        stats['audit_new'] = len(rows)
        stats['audit_amount'] = sum(r['contract_amount'] or 0 for r in rows) or None
        details['audit'] = [{
            'xuhao': r['xuhao'], 'project': r['project_name'] or '',
            'apply_unit': r['apply_unit'] or '',
            'type': r['audit_type'] or 'budget',
            'amount': r['contract_amount'] if r['contract_amount'] is not None else r['gaisuan_amount'],
        } for r in rows[:MAX_DETAIL_ROWS]]

        # ---- 会议：本周新增 ----
        rows = c.execute('''
            SELECT m.id, m.title, m.time, m.location,
                   (SELECT COUNT(*) FROM meeting_member mm WHERE mm.meeting_id = m.id) AS members
            FROM meeting m
            WHERE datetime(m.created_at, 'localtime') >= ? AND datetime(m.created_at, 'localtime') < ?
            ORDER BY m.id
        ''', (ws_s, we_s)).fetchall()
        stats['meeting_new'] = len(rows)
        details['meeting'] = [{
            'title': r['title'] or '', 'time': r['time'] or '',
            'location': r['location'] or '', 'members': int(r['members'] or 0),
        } for r in rows[:MAX_DETAIL_ROWS]]

        # ---- 督办公文当前状态快照（生成时点）----
        status_now = {}
        for r in c.execute("SELECT zhuangtai, COUNT(*) FROM gongwen GROUP BY zhuangtai"):
            status_now[r[0] or '未填'] = int(r[1] or 0)
        stats['status_now'] = status_now

        # ---- "存在问题"事项清单（供 AI 与明细展示）----
        rows = c.execute('''
            SELECT xuhao, laiwen_jiguan, wenhao, file_content, zeren_bumen
            FROM gongwen WHERE zhuangtai = '存在问题' ORDER BY pishi_date
        ''').fetchall()
        details['problems'] = [{
            'xuhao': r['xuhao'], 'jiguan': r['laiwen_jiguan'] or '',
            'wenhao': r['wenhao'] or '', 'content': (r['file_content'] or '')[:100],
            'dept': r['zeren_bumen'] or '',
        } for r in rows[:MAX_DETAIL_ROWS]]

        return stats, details
    finally:
        conn.close()


# ==================== AI 综述 ====================

AI_SYSTEM_PROMPT = """你是一位政务办公文字助手。请根据用户提供的某一周工作数据，撰写一份正式的工作周综述。

要求：
1. 300 字左右，公文风格，客观平实，用数字说话；
2. 建议结构：总体情况 → 督办公文办理情况 → 签批、审计、会议等其他工作 → 需关注事项（仅基于"存在问题"状态事项，若无则不写）；
3. 只能使用数据中出现的事实与数字，严禁编造；数量为 0 的类别一笔带过或省略；
4. 直接输出综述正文，不要标题、不要 JSON、不要任何解释。"""


def _build_ai_input(ws, we, stats, details):
    """把周数据整理为一段供模型阅读的纯文本。"""
    lines = []
    lines.append('统计周期：%s（周一）至 %s（周日）' % (
        ws.strftime('%Y-%m-%d'), (we - timedelta(days=1)).strftime('%Y-%m-%d')))
    lines.append('新增督办公文：%d 件' % stats.get('gongwen_new', 0))
    done = details.get('gongwen_done', [])
    lines.append('本周办结：%d 件%s' % (
        stats.get('gongwen_done', 0),
        ('（' + '；'.join(d['desc'] for d in done[:MAX_AI_ITEMS]) + '）') if done else ''))
    gn = details.get('gongwen_new', [])
    if gn:
        lines.append('本周新增督办事项：' + '；'.join(
            (d['wenhao'] or d['jiguan'] or '') + ' ' + d['content'][:40]
            for d in gn[:MAX_AI_ITEMS]))
    lines.append('新增领导签批：纸质 %d 件、电子 %d 件' % (
        stats.get('sign_paper', 0), stats.get('sign_electronic', 0)))
    au = details.get('audit', [])
    lines.append('新增审计台账项目：%d 项%s' % (
        stats.get('audit_new', 0),
        ('（' + '；'.join(d['project'][:30] for d in au[:MAX_AI_ITEMS]) + '）') if au else ''))
    mt = details.get('meeting', [])
    lines.append('新增会议：%d 场%s' % (
        stats.get('meeting_new', 0),
        ('（' + '；'.join(d['title'][:30] for d in mt[:MAX_AI_ITEMS]) + '）') if mt else ''))
    sn = stats.get('status_now') or {}
    lines.append('截至统计时点督办公文状态：' + '、'.join(
        '%s %d 件' % (k, v) for k, v in sn.items()))
    pb = details.get('problems', [])
    if pb:
        lines.append('当前"存在问题"状态事项：' + '；'.join(
            d['content'][:40] for d in pb[:10]))
    return '\n'.join(lines)


def _request_ai_summary(user_text):
    """遍历模型池调用 AI 生成综述。返回 (text, model)；失败返回 (None, None)。"""
    from utils import ai_models
    from utils.ai_helper import is_ai_available, _post_json, _strip_think

    if not is_ai_available():
        return None, None
    pool = ai_models.candidates()
    if not pool:
        return None, None

    import time as _time
    for m in pool[:3]:
        model = m['id']
        payload = {
            'model': model,
            'messages': [
                {'role': 'system', 'content': AI_SYSTEM_PROMPT},
                {'role': 'user', 'content': user_text},
            ],
            'temperature': 0.3,
            'max_tokens': 1024,
            'stream': False,
        }
        t0 = _time.time()
        try:
            status, data = _post_json(payload, AI_TIMEOUT)
            ms = int((_time.time() - t0) * 1000)
            err_text = data[:300].decode('utf-8', 'ignore')

            if status in (401, 403):
                print('⚠️ AI 鉴权失败 HTTP %d: %s' % (status, err_text))
                return None, None
            if status >= 400:
                print('⚠️ [%s] HTTP %d: %s' % (model, status, err_text))
                ai_models.record(model, False, ms, 'HTTP %d' % status)
                continue

            body = json.loads(data.decode('utf-8'))
            content = body['choices'][0]['message']['content'].strip()
            content = _strip_think(content)
            if content.startswith('```'):
                content = content.split('\n', 1)[1] if '\n' in content else content[3:]
                if content.rstrip().endswith('```'):
                    content = content.rstrip()[:-3]
            content = content.strip()
            if len(content) < 30:
                print('⚠️ [%s] 综述过短，视为失败: %s' % (model, content[:80]))
                ai_models.record(model, False, ms, '综述过短')
                continue

            ai_models.record(model, True, ms)
            return content, model
        except Exception as e:
            ms = int((_time.time() - t0) * 1000)
            print('⚠️ [%s] 周综述生成失败，尝试下一个模型: %s' % (model, e))
            ai_models.record(model, False, ms, str(e))
            continue
    return None, None


def _run_ai_for_week(ws_s):
    """后台线程：为指定周生成 AI 综述并写回数据库。"""
    ws, we = week_range(ws_s)
    conn = sqlite3.connect(DB_PATH)
    try:
        row = conn.execute(
            'SELECT stats_json, detail_json FROM weekly_summary WHERE week_start = ?',
            (ws.isoformat(),)).fetchone()
        if not row:
            return
        stats = json.loads(row[0] or '{}')
        details = json.loads(row[1] or '{}')
        conn.execute(
            "UPDATE weekly_summary SET ai_status = 'pending' WHERE week_start = ?",
            (ws.isoformat(),))
        conn.commit()
    finally:
        conn.close()

    try:
        text, model = _request_ai_summary(_build_ai_input(ws, we, stats, details))
    except Exception:
        traceback.print_exc()
        text, model = None, None

    conn = sqlite3.connect(DB_PATH)
    try:
        if text:
            conn.execute(
                'UPDATE weekly_summary SET ai_summary = ?, ai_model = ?, ai_status = ? '
                "WHERE week_start = ?", (text, model, 'ok', ws.isoformat()))
        else:
            conn.execute(
                "UPDATE weekly_summary SET ai_status = 'failed' WHERE week_start = ?",
                (ws.isoformat(),))
        conn.commit()
    finally:
        conn.close()


# ==================== 生成与查询 ====================

def generate(week_start, ai='skip', force=False):
    """生成（或读取）一周的总结并入库。

    ai: 'sync' 同步生成 AI 综述 / 'async' 后台线程生成 / 'skip' 不生成
    force: True 时丢弃已有记录重新统计
    返回该周记录 dict（无 AI 时 ai_summary 为 None）。
    """
    ws, we = week_range(week_start)
    ws_s = ws.isoformat()
    we_s = (we - timedelta(days=1)).isoformat()

    with _gen_lock:
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            ensure_table(conn)
            if not force:
                row = conn.execute(
                    'SELECT * FROM weekly_summary WHERE week_start = ?', (ws_s,)).fetchone()
                if row:
                    return dict(row)

            stats, details = collect(ws, we)
            conn.execute('''
                INSERT OR REPLACE INTO weekly_summary
                    (week_start, week_end, stats_json, detail_json, ai_summary, ai_model, ai_status)
                VALUES (?, ?, ?, ?, NULL, NULL, ?)
            ''', (ws_s, we_s,
                  json.dumps(stats, ensure_ascii=False),
                  json.dumps(details, ensure_ascii=False),
                  'pending' if ai != 'skip' else 'none'))
            conn.commit()
            row = conn.execute(
                'SELECT * FROM weekly_summary WHERE week_start = ?', (ws_s,)).fetchone()
            rec = dict(row)
        finally:
            conn.close()

    if ai == 'sync':
        _run_ai_for_week(ws_s)
        conn = sqlite3.connect(DB_PATH)
        conn.row_factory = sqlite3.Row
        try:
            rec = dict(conn.execute(
                'SELECT * FROM weekly_summary WHERE week_start = ?', (ws_s,)).fetchone())
        finally:
            conn.close()
    elif ai == 'async':
        t = threading.Thread(target=_run_ai_for_week, args=(ws_s,), daemon=True)
        t.start()
    return rec


def ensure_missing(max_back=8):
    """补齐缺失的历史周总结。AI 仅对最近一个已完成周异步生成。
    返回本次新生成的周起始日列表。"""
    today = date.today()
    this_monday = monday_of(today)
    latest_done = this_monday - timedelta(days=7)

    # 系统最早活动时间（本地），早于该周的不再生成（避免一串全零周）
    earliest = None
    try:
        conn = sqlite3.connect(DB_PATH)
        c = conn.cursor()
        for tbl in ('gongwen', 'lingdao_pishi', 'audit_taizhang', 'meeting'):
            r = c.execute(
                "SELECT MIN(datetime(created_at, 'localtime')) FROM %s" % tbl).fetchone()
            if r and r[0] and (earliest is None or r[0] < earliest):
                earliest = r[0]
        conn.close()
    except Exception:
        pass
    earliest_date = date.fromisoformat(earliest[:10]) if earliest else None

    generated = []
    for i in range(1, max_back + 1):
        ws = this_monday - timedelta(days=7 * i)
        if earliest_date and (ws + timedelta(days=7)) <= earliest_date:
            break  # 该周结束仍早于系统最早活动，无需再往前
        try:
            generate(ws, ai=('async' if ws == latest_done else 'skip'))
            generated.append(ws.isoformat())
        except Exception:
            traceback.print_exc()
    return generated


def get_saved_weeks():
    """返回已保存的周起始日列表（新→旧）。"""
    conn = sqlite3.connect(DB_PATH)
    try:
        ensure_table(conn)
        rows = conn.execute(
            'SELECT week_start, week_end FROM weekly_summary ORDER BY week_start DESC').fetchall()
        return [{'week_start': r[0], 'week_end': r[1]} for r in rows]
    finally:
        conn.close()


def generate_previous_week(ai='sync'):
    """供调度器调用：生成上一周（最近完成的自然周）总结。"""
    last_monday = monday_of(date.today()) - timedelta(days=7)
    rec = generate(last_monday, ai=ai)
    print('✅ 周总结已生成：%s 至 %s（AI: %s）' % (
        rec.get('week_start'), rec.get('week_end'), rec.get('ai_status')))
    return rec

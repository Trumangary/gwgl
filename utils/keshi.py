# -*- coding: utf-8 -*-
"""来文登记（综合二科）

定位：补齐「批文送达科室 → 送领导签批」这段过程的时间记录。
边界：单科室（综合二科）使用，只登记「送达科室时间」，不设值班室签收环节。

期限口径（2026-11-06 定稿）：
    到期日 = 送达日期 + 时限天数（默认 3 天）
    剩余 N = 到期日 - 今天
    N < 0            → 警告（红），显示超期天数
    N == 0           → 预警（黄），今日到期
    0 < N <= 提前量  → 预警（黄），提前量默认 0
    其他             → 正常
"""
import json
import sqlite3
from datetime import date, datetime, timedelta

from config import DB_PATH

TABLE = 'keshi_laiwen'

STATE_TODO = '待办'
STATE_SENT = '已送签'
STATE_DONE = '已签批'

MODE_NATURAL = 'natural'
MODE_WORKDAY = 'workday'

DEFAULT_DAYS = 3
DEFAULT_LEAD = 0
DEFAULT_MODE = MODE_NATURAL

KEY_DAYS = 'keshi_xianshi_tianshu'
KEY_LEAD = 'keshi_yujing_tiqian'
KEY_MODE = 'keshi_jishi_fangshi'
KEY_HOLIDAYS = 'keshi_holidays'

LEVEL_OK, LEVEL_ALERT, LEVEL_WARN, LEVEL_DONE = 'ok', 'alert', 'warn', 'done'


# ==================== 基础 ====================

def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA busy_timeout=10000')
    except Exception:
        pass
    return conn


def parse_dt(value):
    """宽松解析日期时间：支持 'YYYY-MM-DD HH:MM'、ISO 'T' 分隔、纯日期。"""
    s = (value or '').strip().replace('T', ' ')
    if not s:
        return None
    for fmt in ('%Y-%m-%d %H:%M:%S', '%Y-%m-%d %H:%M', '%Y-%m-%d'):
        try:
            return datetime.strptime(s, fmt)
        except ValueError:
            continue
    return None


def fmt_dt(dt):
    return dt.strftime('%Y-%m-%d %H:%M') if dt else ''


# ==================== 设置 ====================

def get_settings():
    cfg = {'days': DEFAULT_DAYS, 'lead': DEFAULT_LEAD,
           'mode': DEFAULT_MODE, 'holidays': ''}
    try:
        conn = _conn()
        rows = conn.execute(
            'SELECT key, value FROM system_settings WHERE key IN (?,?,?,?)',
            (KEY_DAYS, KEY_LEAD, KEY_MODE, KEY_HOLIDAYS)).fetchall()
        conn.close()
    except sqlite3.Error:
        return cfg
    kv = {r['key']: r['value'] for r in rows}
    try:
        if kv.get(KEY_DAYS):
            cfg['days'] = max(0, int(float(kv[KEY_DAYS])))
    except (TypeError, ValueError):
        pass
    try:
        if kv.get(KEY_LEAD) not in (None, ''):
            cfg['lead'] = max(0, int(float(kv[KEY_LEAD])))
    except (TypeError, ValueError):
        pass
    if kv.get(KEY_MODE) in (MODE_NATURAL, MODE_WORKDAY):
        cfg['mode'] = kv[KEY_MODE]
    cfg['holidays'] = kv.get(KEY_HOLIDAYS) or ''
    return cfg


def save_settings(days, lead, mode, holidays_text):
    mode = mode if mode in (MODE_NATURAL, MODE_WORKDAY) else DEFAULT_MODE
    try:
        days = max(0, int(days))
    except (TypeError, ValueError):
        days = DEFAULT_DAYS
    try:
        lead = max(0, int(lead))
    except (TypeError, ValueError):
        lead = DEFAULT_LEAD

    # 节假日：每行一个 YYYY-MM-DD，过滤非法行后以 JSON 存库
    items = []
    for line in (holidays_text or '').replace(',', '\n').replace('，', '\n').splitlines():
        s = line.strip()
        if not s:
            continue
        dt = parse_dt(s)
        if dt:
            items.append(dt.date().isoformat())
    items = sorted(set(items))

    conn = _conn()
    try:
        for k, v in ((KEY_DAYS, str(days)), (KEY_LEAD, str(lead)),
                     (KEY_MODE, mode), (KEY_HOLIDAYS, json.dumps(items))):
            conn.execute('INSERT OR REPLACE INTO system_settings (key, value) VALUES (?, ?)',
                         (k, v))
        conn.commit()
    finally:
        conn.close()
    return {'days': days, 'lead': lead, 'mode': mode, 'holidays': items}


def holiday_set(raw=None):
    if raw is None:
        raw = get_settings()['holidays']
    dates = set()
    if not raw:
        return dates
    try:
        items = json.loads(raw) if raw.strip().startswith('[') else \
            [x.strip() for x in raw.replace('，', '\n').splitlines()]
    except (ValueError, AttributeError):
        items = []
    for it in items:
        dt = parse_dt(str(it))
        if dt:
            dates.add(dt.date())
    return dates


# ==================== 期限计算 ====================

def add_workdays(start, days, holidays=None):
    """从 start 次日起累加工作日，跳过周六日与节假日。"""
    holidays = holidays or set()
    cur, added = start, 0
    while added < days:
        cur += timedelta(days=1)
        if cur.weekday() >= 5 or cur in holidays:
            continue
        added += 1
    return cur


def calc_due(songda_dt, days, mode=MODE_NATURAL, holidays=None):
    """返回 (到期日 date, 说明文字)。"""
    days = max(0, int(days))
    base = songda_dt.date()
    if mode == MODE_WORKDAY:
        due = add_workdays(base, days, holidays)
        note = '%d 个工作日' % days
    else:
        due = base + timedelta(days=days)
        note = '%d 天' % days
    return due, note


def judge(due_date, today=None, lead=DEFAULT_LEAD):
    """按到期日判定提示级别。"""
    today = today or date.today()
    n = (due_date - today).days
    if n < 0:
        return {'level': LEVEL_WARN, 'remain': n, 'label': '超期 %d 天' % (-n)}
    if n == 0:
        return {'level': LEVEL_ALERT, 'remain': 0, 'label': '今日到期'}
    if n <= lead:
        return {'level': LEVEL_ALERT, 'remain': n, 'label': '剩余 %d 天' % n}
    return {'level': LEVEL_OK, 'remain': n, 'label': '剩余 %d 天' % n}


# ==================== 查询 ====================

def _decorate(row, today, lead):
    d = dict(row)
    due = parse_dt(d.get('daoqi_riqi'))
    if d.get('zhuangtai') == STATE_TODO and due:
        j = judge(due.date(), today, lead)
        d['level'], d['remain'], d['remain_label'] = j['level'], j['remain'], j['label']
    else:
        d['level'] = LEVEL_DONE
        d['remain'] = None
        d['remain_label'] = {'已送签': '已送签', '已签批': '已签批'}.get(d.get('zhuangtai'), '')
    sd = parse_dt(d.get('songda_shijian'))
    d['songda_date'] = sd.strftime('%Y-%m-%d') if sd else ''
    d['songda_time'] = sd.strftime('%H:%M') if sd else ''
    d['songda_input'] = sd.strftime('%Y-%m-%dT%H:%M') if sd else ''
    return d


def list_records(state=STATE_TODO, kw='', d1='', d2='', today=None):
    today = today or date.today()
    cfg = get_settings()
    sql = ['SELECT * FROM ' + TABLE + ' WHERE 1=1']
    params = []
    if state:
        sql.append('AND zhuangtai = ?')
        params.append(state)
    if kw:
        sql.append('AND (laiwen_jiguan LIKE ? OR wenhao LIKE ? OR file_content LIKE ? OR beizhu LIKE ?)')
        params.extend(['%' + kw + '%'] * 4)
    if d1:
        sql.append('AND substr(songda_shijian,1,10) >= ?')
        params.append(d1)
    if d2:
        sql.append("AND substr(songda_shijian,1,10) <= ?")
        params.append(d2)
    if state == STATE_TODO:
        sql.append('ORDER BY daoqi_riqi ASC, songda_shijian ASC')
    else:
        sql.append('ORDER BY songda_shijian DESC, id DESC')

    conn = _conn()
    try:
        rows = conn.execute(' '.join(sql), params).fetchall()
    finally:
        conn.close()
    return [_decorate(r, today, cfg['lead']) for r in rows]


def get_record(rid):
    conn = _conn()
    try:
        row = conn.execute('SELECT * FROM ' + TABLE + ' WHERE id = ?', (rid,)).fetchone()
    finally:
        conn.close()
    return dict(row) if row else None


def wenhao_usage(wenhao, exclude_id=None):
    """同文号登记情况：{count, last_songda}。exclude_id 用于编辑时排除自身。"""
    wenhao = (wenhao or '').strip()
    if not wenhao:
        return {'count': 0, 'last_songda': ''}
    conn = _conn()
    try:
        sql = 'SELECT songda_shijian FROM ' + TABLE + ' WHERE wenhao = ?'
        params = [wenhao]
        if exclude_id:
            sql += ' AND id != ?'
            params.append(exclude_id)
        sql += ' ORDER BY songda_shijian DESC'
        rows = conn.execute(sql, params).fetchall()
    finally:
        conn.close()
    return {'count': len(rows), 'last_songda': rows[0]['songda_shijian'] if rows else ''}


def stats(today=None):
    today = today or date.today()
    cfg = get_settings()
    conn = _conn()
    try:
        rows = conn.execute(
            'SELECT id, songda_shijian, daoqi_riqi, zhuangtai, songqian_shijian FROM ' + TABLE
        ).fetchall()
        month_prefix = today.strftime('%Y-%m')
        recent = (today - timedelta(days=30)).isoformat()
        stays = conn.execute(
            "SELECT AVG((julianday(songqian_shijian) - julianday(songda_shijian)) * 24) "
            "FROM " + TABLE + " WHERE songqian_shijian IS NOT NULL AND songqian_shijian != '' "
            "AND substr(songda_shijian,1,10) >= ?", (recent,)).fetchone()
    finally:
        conn.close()

    s = {'todo': 0, 'alert': 0, 'warn': 0, 'sent_month': 0,
         'avg_stay_hours': round(stays[0], 1) if stays and stays[0] is not None else None}
    for r in rows:
        if r['zhuangtai'] == STATE_TODO:
            s['todo'] += 1
            due = parse_dt(r['daoqi_riqi'])
            if due:
                lv = judge(due.date(), today, cfg['lead'])['level']
                if lv == LEVEL_ALERT:
                    s['alert'] += 1
                elif lv == LEVEL_WARN:
                    s['warn'] += 1
        if r['songqian_shijian'] and str(r['songqian_shijian']).startswith(month_prefix):
            s['sent_month'] += 1
    return s


def badge_count():
    try:
        conn = _conn()
        try:
            row = conn.execute('SELECT COUNT(*) FROM ' + TABLE + ' WHERE zhuangtai = ?',
                               (STATE_TODO,)).fetchone()
        finally:
            conn.close()
        return int(row[0] or 0)
    except sqlite3.Error:
        return 0


def dashboard_lists(limit=6, today=None):
    """首页待办面板：待办记录按级别分组，各取前 limit 条。"""
    try:
        rows = list_records(state=STATE_TODO, today=today)
    except sqlite3.Error:
        rows = []
    buckets = {'warn': [], 'alert': [], 'ok': []}
    for r in rows:
        buckets.setdefault(r['level'], []).append(r)
    return {
        'warn': buckets['warn'][:limit],
        'alert': buckets['alert'][:limit],
        'ok': buckets['ok'][:limit],
        'total': len(rows),
    }


# ==================== 写入 ====================

def _payload(form):
    songda = parse_dt(form.get('songda'))
    if not songda:
        return None, '送达科室时间无效，请重新填写'
    cfg = get_settings()
    try:
        days = int(form.get('xianshi_tianshu') or cfg['days'])
    except (TypeError, ValueError):
        days = cfg['days']
    days = max(0, days)
    mode = form.get('jishi_fangshi') or cfg['mode']
    mode = mode if mode in (MODE_NATURAL, MODE_WORKDAY) else cfg['mode']
    due, _note = calc_due(songda, days, mode, holiday_set())
    return {
        'songda_shijian': fmt_dt(songda),
        'laiwen_jiguan': (form.get('laiwen_jiguan') or '').strip(),
        'wenhao': (form.get('wenhao') or '').strip(),
        'file_content': (form.get('file_content') or '').strip(),
        'xianshi_tianshu': days,
        'jishi_fangshi': mode,
        'daoqi_riqi': due.isoformat(),
        'beizhu': (form.get('beizhu') or '').strip(),
    }, None


def create(form):
    data, err = _payload(form)
    if err:
        return None, err
    data['zhuangtai'] = STATE_TODO
    from utils.db import insert_with_next_xuhao
    ok, new_id, error = insert_with_next_xuhao(TABLE, data)
    if not ok:
        return None, error or '写入失败'
    return new_id, None


def update(rid, form):
    data, err = _payload(form)
    if err:
        return False, err
    sets = ', '.join('%s = ?' % k for k in data)
    conn = _conn()
    try:
        conn.execute('UPDATE ' + TABLE + ' SET ' + sets + ' WHERE id = ?',
                     list(data.values()) + [rid])
        conn.commit()
    except sqlite3.Error as e:
        conn.rollback()
        return False, str(e)
    finally:
        conn.close()
    return True, None


def mark_sent(rid, when=None):
    """送签：仅待办记录可送签，防止覆盖已签批状态。返回 (送签时间, 错误)。"""
    rec = get_record(rid)
    if not rec:
        return None, '记录不存在'
    if rec.get('zhuangtai') != STATE_TODO:
        return None, '仅待办记录可送签（当前状态：%s）' % rec.get('zhuangtai')
    dt = parse_dt(when) if when else datetime.now()
    dt = dt or datetime.now()
    conn = _conn()
    try:
        conn.execute('UPDATE ' + TABLE + " SET zhuangtai = ?, songqian_shijian = ? WHERE id = ?",
                     (STATE_SENT, fmt_dt(dt), rid))
        conn.commit()
    finally:
        conn.close()
    return fmt_dt(dt), None


SIGN_LABEL = {'paper': '领导签批', 'electronic': '电子签批'}


def _sign_type_of(wenhao):
    """与签批台账一致的渠道判定：DB数字 / X数字 / GW数字 开头为电子签批。
    判定函数在 routes.lingdao，这里延迟导入避免模块环。"""
    try:
        from routes.lingdao import get_sign_type_from_wenhao
        return get_sign_type_from_wenhao(wenhao)
    except Exception:
        return 'paper'


def mark_pishi(rid, pishi_text, pishi_date=None):
    """转签批：写入签批台账并回填关联 id；同文号已存在则只关联不新建。

    渠道判定与查重口径与签批模块保持一致：
    - 新建时按文号格式分流 paper/electronic（电子台账无序号，xuhao 置 NULL）。
    - 新建走写锁事务并在锁内复核正式文号查重（make_dup_guard），防并发重复。
    - 关联已有记录时，若该记录批示为空且本次填写了批示，则回填（不覆盖）。"""
    rec = get_record(rid)
    if not rec:
        return None, '记录不存在'
    if rec.get('zhuangtai') == STATE_DONE:
        return None, '该记录已转签批，无需重复操作'
    dt = parse_dt(pishi_date) if pishi_date else datetime.now()
    dt = dt or datetime.now()

    wenhao = (rec.get('wenhao') or '').strip()
    title = (rec.get('file_content') or '').strip()
    if not wenhao and not title:
        return None, '该记录未填文号与标题，无法在签批台账定位，请先编辑补录'

    conn = _conn()
    try:
        exist = None
        if wenhao:
            exist = conn.execute('SELECT id, xuhao, sign_type, lingdao_pishi FROM lingdao_pishi '
                                 'WHERE wenhao = ? ORDER BY id DESC', (wenhao,)).fetchone()
        elif title:
            exist = conn.execute('SELECT id, xuhao, sign_type, lingdao_pishi FROM lingdao_pishi '
                                 'WHERE file_content = ? ORDER BY id DESC', (title,)).fetchone()
    finally:
        conn.close()

    filled = False
    if exist:
        pishi_id, pishi_xuhao, created = exist['id'], exist['xuhao'], False
        st = exist['sign_type'] or 'paper'
        if (pishi_text or '').strip() and not (exist['lingdao_pishi'] or '').strip():
            conn = _conn()
            try:
                conn.execute('UPDATE lingdao_pishi SET lingdao_pishi = ? WHERE id = ?',
                             (pishi_text, pishi_id))
                conn.commit()
            finally:
                conn.close()
            filled = True
    else:
        from utils.db import insert_with_next_xuhao, insert_guarded
        from utils.wenhao_check import make_dup_guard
        songda = parse_dt(rec['songda_shijian'])
        st = _sign_type_of(wenhao) if wenhao else 'paper'
        data = {
            'file_time': songda.strftime('%Y-%m-%d') if songda else dt.strftime('%Y-%m-%d'),
            'laiwen_jiguan': rec.get('laiwen_jiguan') or '',
            'wenhao': wenhao,
            'file_content': title,
            'lingdao_pishi': pishi_text or '',
            'pishi_date': dt.strftime('%Y-%m-%d'),
            'sign_type': st,
        }
        guard = make_dup_guard(wenhao, st) if wenhao else None
        if st == 'paper':
            ok, new_id, err = insert_with_next_xuhao('lingdao_pishi', data,
                                                     scope_where="sign_type='paper'",
                                                     precheck=guard)
        else:
            data['xuhao'] = None
            ok, new_id, err = insert_guarded('lingdao_pishi', data, precheck=guard)
        if not ok:
            return None, err or '写入签批台账失败'
        conn = _conn()
        try:
            row = conn.execute('SELECT xuhao FROM lingdao_pishi WHERE id = ?', (new_id,)).fetchone()
        finally:
            conn.close()
        pishi_id, pishi_xuhao, created = new_id, (row['xuhao'] if row else None), True

    conn = _conn()
    try:
        conn.execute(
            'UPDATE ' + TABLE + ' SET zhuangtai = ?, pishi_shijian = ?, lingdao_pishi_id = ? WHERE id = ?',
            (STATE_DONE, fmt_dt(dt), pishi_id, rid))
        conn.commit()
    finally:
        conn.close()
    return {'pishi_id': pishi_id, 'xuhao': pishi_xuhao,
            'xuhao_label': str(pishi_xuhao) if pishi_xuhao is not None else '—',
            'created': created, 'sign_type': st,
            'label': SIGN_LABEL.get(st, '签批'), 'filled': filled}, None


def remove(rid):
    conn = _conn()
    try:
        row = conn.execute('SELECT zhuangtai FROM ' + TABLE + ' WHERE id = ?', (rid,)).fetchone()
        if not row:
            return False, '记录不存在'
        if row['zhuangtai'] != STATE_TODO:
            return False, '已送签或已签批的记录不可删除'
        conn.execute('DELETE FROM ' + TABLE + ' WHERE id = ?', (rid,))
        conn.commit()
    finally:
        conn.close()
    return True, None

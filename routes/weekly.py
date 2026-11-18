# -*- coding: utf-8 -*-
"""周总结页面路由"""
from flask import Blueprint, render_template, request, redirect, url_for, jsonify
from datetime import date, timedelta

from utils import weekly_summary

weekly_bp = Blueprint('weekly', __name__, url_prefix='/weekly')


def _resolve_view(week_param):
    """解析要展示的周。
    - None：优先展示最近一个已完成周（已入库），否则实时展示本周
    - 'live'：本周（进行中，实时统计，不落库）
    - 'YYYY-MM-DD'：指定周（缺失则即时补算，不含 AI）
    返回 (record_dict, is_live, week_start_str)
    """
    if week_param == 'live':
        ws = weekly_summary.monday_of(date.today())
        stats, details = weekly_summary.collect(*weekly_summary.week_range(ws))
        return {
            'week_start': ws.isoformat(),
            'week_end': (ws + timedelta(days=7)).isoformat(),
            'stats_json': _dumps(stats),
            'detail_json': _dumps(details),
            'ai_summary': None, 'ai_model': None, 'ai_status': 'none',
        }, True, ws.isoformat()

    if week_param:
        try:
            rec = weekly_summary.generate(week_param, ai='skip')
            return rec, False, rec['week_start']
        except Exception:
            pass

    # 默认：最近一个已完成周
    weeks = weekly_summary.get_saved_weeks()
    latest_done = weekly_summary.monday_of(date.today()) - timedelta(days=7)
    for w in weeks:
        if w['week_start'] == latest_done.isoformat():
            rec = weekly_summary.generate(latest_done, ai='skip')
            return rec, False, rec['week_start']
    if weeks:
        rec = weekly_summary.generate(weeks[0]['week_start'], ai='skip')
        return rec, False, rec['week_start']
    # 库里什么都没有：回退本周实时视图
    ws = weekly_summary.monday_of(date.today())
    stats, details = weekly_summary.collect(*weekly_summary.week_range(ws))
    return {
        'week_start': ws.isoformat(),
        'week_end': (ws + timedelta(days=7)).isoformat(),
        'stats_json': _dumps(stats),
        'detail_json': _dumps(details),
        'ai_summary': None, 'ai_model': None, 'ai_status': 'none',
    }, True, ws.isoformat()


def _dumps(obj):
    import json
    return json.dumps(obj, ensure_ascii=False)


@weekly_bp.route('/')
def index():
    try:
        weekly_summary.ensure_missing()
    except Exception:
        import traceback
        traceback.print_exc()

    rec, is_live, week_key = _resolve_view(request.args.get('week'))
    import json as _json
    stats = _json.loads(rec.get('stats_json') or '{}')
    details = _json.loads(rec.get('detail_json') or '{}')

    return render_template(
        'weekly.html',
        rec=rec,
        stats=stats,
        details=details,
        is_live=is_live,
        week_key=week_key,
        weeks=weekly_summary.get_saved_weeks(),
        today=date.today().isoformat(),
    )


@weekly_bp.route('/api/ai')
def api_ai_status():
    """AI 综述状态轮询"""
    week = request.args.get('week') or ''
    conn_status, summary, model = 'none', None, None
    try:
        import sqlite3
        from config import DB_PATH
        conn = sqlite3.connect(DB_PATH)
        row = conn.execute(
            'SELECT ai_status, ai_summary, ai_model FROM weekly_summary WHERE week_start = ?',
            (week,)).fetchone()
        conn.close()
        if row:
            conn_status, summary, model = row[0], row[1], row[2]
    except Exception:
        pass
    return jsonify({'week': week, 'ai_status': conn_status,
                    'ai_summary': summary, 'ai_model': model})


@weekly_bp.route('/regen', methods=['POST'])
def regen():
    """重新生成指定周（含 AI 综述，同步等待）"""
    week = request.form.get('week') or ''
    try:
        weekly_summary.generate(week, ai='sync', force=True)
    except Exception:
        import traceback
        traceback.print_exc()
    return redirect(url_for('weekly.index', week=week))

# -*- coding: utf-8 -*-
"""
会议工具路由 —— 完全对齐 templates/meeting.html
接口：
  GET  /meeting/                         页面
  POST /meeting/api/parse                解析（body: {text}）
  POST /meeting/api/save                 保存（body: {title, time, location, raw_content, leaders[], units[]}）
  GET  /meeting/api/list                 列表（返回数组）
  GET  /meeting/api/detail/<id>          详情
  POST /meeting/api/delete/<id>          删除
  GET  /meeting/api/export/<id>          导出 xlsx（现场手签版：只导单位，签名栏留空，左右分栏）
"""
import io
import json
import time
from datetime import datetime

from flask import (
    Blueprint, render_template, request, jsonify, send_file
)

from config import AI_ENABLED, AI_API_URL, AI_API_KEY
from utils.db import get_db
from utils.meeting_parser import parse_meeting
from utils import ai_models

meeting_bp = Blueprint('meeting', __name__, url_prefix='/meeting')


# ==========================================================
# 页面
# ==========================================================
@meeting_bp.route('/')
def index():
    return render_template('meeting.html')


@meeting_bp.route('/ai')
def ai_page():
    return render_template('meeting_ai.html')


# ==========================================================
# 解析
# ==========================================================
@meeting_bp.route('/api/parse', methods=['POST'])
def api_parse():
    data = request.get_json(silent=True) or {}
    # 前端传的是 {text: '...'}；为兼容，也接受 raw_content
    raw = (data.get('text') or data.get('raw_content') or '').strip()
    use_ai = bool(data.get('use_ai', True))

    if not raw:
        return jsonify({'error': '内容为空'}), 400

    try:
        result, mode, model = parse_meeting(raw, use_ai=use_ai)
    except Exception as e:
        print(f'⚠️ parse_meeting 异常: {e}')
        from utils.meeting_parser import parse_meeting_local
        result = parse_meeting_local(raw)
        mode = 'local'
        model = None

    # ---- 调试日志：在后端窗口看这一行，就知道 AI 有没有被调用 ----
    print(f'🔍 [parse] mode={mode} model={model}  '
          f'leaders={len(result.get("leaders", []))}  '
          f'units={len(result.get("units", []))}')

    return jsonify({
        'title':    result.get('title', ''),
        'time':     result.get('time', ''),
        'location': result.get('location', ''),
        'leaders':  result.get('leaders', []),
        'units':    result.get('units', []),
        'mode':     mode,
        'model':    model,
    })


# ==========================================================
# 保存
# ==========================================================
@meeting_bp.route('/api/save', methods=['POST'])
def api_save():
    data = request.get_json(silent=True) or {}
    title    = (data.get('title') or '').strip()
    time_str = (data.get('time') or '').strip()
    location = (data.get('location') or '').strip()
    raw      = (data.get('raw_content') or '').strip()
    leaders  = data.get('leaders') or []
    units    = data.get('units') or []

    if not title:
        return jsonify({'error': '会议标题不能为空'}), 400

    try:
        conn = get_db()
        c = conn.cursor()
        c.execute(
            'INSERT INTO meeting (title, time, location, raw_content) VALUES (?,?,?,?)',
            (title, time_str, location, raw)
        )
        meeting_id = c.lastrowid

        for name in leaders:
            name = (name or '').strip()
            if name:
                c.execute(
                    'INSERT INTO meeting_member (meeting_id, name, type, status) VALUES (?,?,?,?)',
                    (meeting_id, name, 'leader', '待确认')
                )
        for name in units:
            name = (name or '').strip()
            if name:
                c.execute(
                    'INSERT INTO meeting_member (meeting_id, name, type, status) VALUES (?,?,?,?)',
                    (meeting_id, name, 'unit', '待确认')
                )

        conn.commit()
        conn.close()

        return jsonify({
            'meeting_id': meeting_id,
            'message': '会议保存成功',
        })
    except Exception as e:
        print(f'⚠️ 保存会议失败: {e}')
        return jsonify({'error': f'保存失败: {e}'}), 500


# ==========================================================
# 列表
# ==========================================================
@meeting_bp.route('/api/list', methods=['GET'])
def api_list():
    conn = get_db()
    c = conn.cursor()
    c.execute('''
        SELECT m.id, m.title, m.time,
               (SELECT COUNT(*) FROM meeting_member WHERE meeting_id = m.id) AS total,
               (SELECT COUNT(*) FROM meeting_member WHERE meeting_id = m.id AND status = '已确认') AS done
        FROM meeting m
        ORDER BY m.id DESC
    ''')
    rows = [dict(r) for r in c.fetchall()]
    conn.close()
    return jsonify(rows)


# ==========================================================
# 详情
# ==========================================================
@meeting_bp.route('/api/detail/<int:meeting_id>', methods=['GET'])
def api_detail(meeting_id):
    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM meeting WHERE id = ?', (meeting_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return jsonify({'error': '会议不存在'}), 404

    meeting = dict(row)
    c.execute(
        'SELECT * FROM meeting_member WHERE meeting_id = ? ORDER BY type, id',
        (meeting_id,)
    )
    members = [dict(r) for r in c.fetchall()]
    conn.close()

    return jsonify({'meeting': meeting, 'members': members})


# ==========================================================
# 删除
# ==========================================================
@meeting_bp.route('/api/delete/<int:meeting_id>', methods=['POST'])
def api_delete(meeting_id):
    conn = get_db()
    c = conn.cursor()
    c.execute('DELETE FROM meeting_member WHERE meeting_id = ?', (meeting_id,))
    c.execute('DELETE FROM meeting WHERE id = ?', (meeting_id,))
    conn.commit()
    conn.close()
    return jsonify({'ok': True, 'message': '删除成功'})


# ==========================================================
# 导出签到表（现场手签版）
#   - 只导出"单位"，不导出"领导"
#   - 4 列布局：单位名称 | 签名 | 单位名称 | 签名
#   - 签名栏留空，供现场手写
# ==========================================================
@meeting_bp.route('/api/export/<int:meeting_id>', methods=['GET'])
def api_export(meeting_id):
    from openpyxl import Workbook
    from openpyxl.styles import Font, Alignment, Border, Side

    conn = get_db()
    c = conn.cursor()
    c.execute('SELECT * FROM meeting WHERE id = ?', (meeting_id,))
    row = c.fetchone()
    if not row:
        conn.close()
        return jsonify({'error': '会议不存在'}), 404

    meeting = dict(row)

    # 只取单位，不取领导
    c.execute(
        "SELECT * FROM meeting_member WHERE meeting_id = ? AND type = 'unit' ORDER BY id",
        (meeting_id,)
    )
    units = [dict(r) for r in c.fetchall()]
    conn.close()

    wb = Workbook()
    ws = wb.active
    ws.title = '签到表'

    # ---------- 样式 ----------
    thin = Side(style='thin', color='000000')
    border = Border(left=thin, right=thin, top=thin, bottom=thin)

    def _title_size(text):
        """标题字号自适应：4 列总宽约 92 字符（18pt 下约容纳 22 个汉字），
        超出后每超 2 字降 1 号，最低 12 号。"""
        tl = len(text or '')
        if tl <= 22:
            return 18
        return max(12, round(18 - (tl - 22) / 2))

    title_text = (meeting.get('title') or '会议') + ' 签到表'
    font_title = Font(size=_title_size(title_text), bold=True, name='微软雅黑')
    font_sub   = Font(size=18, name='微软雅黑')
    font_head  = Font(size=18, bold=True, name='微软雅黑')
    font_cell  = Font(size=18, name='微软雅黑')
    align_center = Alignment(horizontal='center', vertical='center', wrap_text=True)
    align_left   = Alignment(horizontal='left',   vertical='center', wrap_text=True)

    row_idx = 1

    # ---------- 标题 ----------
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=4)
    cell = ws.cell(row=row_idx, column=1, value=title_text)
    cell.font = font_title
    cell.alignment = align_center
    ws.row_dimensions[row_idx].height = 36
    row_idx += 1

    # ---------- 时间 ----------
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=4)
    cell = ws.cell(row=row_idx, column=1,
                   value=f"会议时间：{meeting.get('time') or ''}")
    cell.font = font_sub
    cell.alignment = align_left
    ws.row_dimensions[row_idx].height = 26
    row_idx += 1

    # ---------- 地点 ----------
    ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=4)
    cell = ws.cell(row=row_idx, column=1,
                   value=f"会议地点：{meeting.get('location') or ''}")
    cell.font = font_sub
    cell.alignment = align_left
    ws.row_dimensions[row_idx].height = 26
    row_idx += 1

    # ---------- 表头 ----------
    headers = ['单位名称', '签名', '单位名称', '签名']
    for col, h in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=col, value=h)
        cell.font = font_head
        cell.alignment = align_center
        cell.border = border
    ws.row_dimensions[row_idx].height = 30
    row_idx += 1

    # ---------- 左右分栏填充 ----------
    n = len(units)
    half = (n + 1) // 2
    left_units  = units[:half]
    right_units = units[half:]
    rows_needed = max(len(left_units), len(right_units))

    for i in range(rows_needed):
        # 左栏
        left_name = left_units[i].get('name', '') if i < len(left_units) else ''
        ws.cell(row=row_idx, column=1, value=left_name).font = font_cell
        ws.cell(row=row_idx, column=2, value='').font = font_cell

        # 右栏
        right_name = right_units[i].get('name', '') if i < len(right_units) else ''
        ws.cell(row=row_idx, column=3, value=right_name).font = font_cell
        ws.cell(row=row_idx, column=4, value='').font = font_cell

        # 边框与对齐
        for col in range(1, 5):
            cc = ws.cell(row=row_idx, column=col)
            cc.border = border
            if col in (1, 3):
                cc.alignment = align_center  # 单位名称居中
            else:
                cc.alignment = align_center  # 签名居中留空
        ws.row_dimensions[row_idx].height = 36
        row_idx += 1

    # 没单位时的兜底
    if not units:
        ws.merge_cells(start_row=row_idx, start_column=1, end_row=row_idx, end_column=4)
        cell = ws.cell(row=row_idx, column=1, value='（无参会单位）')
        cell.font = font_cell
        cell.alignment = align_center
        ws.row_dimensions[row_idx].height = 30

    # ---------- 列宽 ----------
    ws.column_dimensions['A'].width = 32
    ws.column_dimensions['B'].width = 14
    ws.column_dimensions['C'].width = 32
    ws.column_dimensions['D'].width = 14

    buf = io.BytesIO()
    wb.save(buf)
    buf.seek(0)

    title_part = (meeting.get('title') or '会议')[:20]
    filename = f"签到表_{title_part}_{datetime.now().strftime('%Y%m%d')}.xlsx"
    return send_file(
        buf,
        as_attachment=True,
        download_name=filename,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )


# ==========================================================
# AI 模型池管理
# ==========================================================
@meeting_bp.route('/api/ai/models', methods=['GET'])
def api_ai_models():
    """列出池内模型与健康度，供管理页展示。"""
    pool = ai_models.get_pool()
    stats = ai_models._stats_map()
    prefer = ai_models.get_preferred()
    models = []
    for m in sorted(pool, key=lambda x: x['priority']):
        s = stats.get(m['id']) or {}
        ok_n = int(s.get('ok_count') or 0)
        fail_n = int(s.get('fail_count') or 0)
        total = ok_n + fail_n
        models.append({
            'id': m['id'],
            'desc': m['desc'],
            'think': m['think'],
            'ok_count': ok_n,
            'fail_count': fail_n,
            'success_rate': round(ok_n * 100.0 / total, 1) if total else None,
            'avg_ms': int(s.get('avg_ms') or 0) or None,
            'consec_fail': int(s.get('consec_fail') or 0),
            'last_ok': s.get('last_ok'),
            'last_error': s.get('last_error'),
        })
    return jsonify({
        'models': models,
        'preferred': prefer,
        'auto': not prefer,
        'ai_enabled': AI_ENABLED,
        'key_configured': bool(AI_API_URL and AI_API_KEY),
    })


@meeting_bp.route('/api/ai/prefer', methods=['POST'])
def api_ai_prefer():
    """指定默认调用模型；model 为空恢复自动择优。"""
    data = request.get_json(silent=True) or {}
    model = (data.get('model') or '').strip()
    if model:
        pool_ids = {m['id'] for m in ai_models.get_pool()}
        if model not in pool_ids:
            return jsonify({'error': f'模型 {model} 不在可用池中'}), 400
    ai_models.set_preferred(model)
    return jsonify({'ok': True, 'preferred': model, 'message': ('已恢复自动择优' if not model else f'已指定默认模型 {model}')})


@meeting_bp.route('/api/ai/test', methods=['POST'])
def api_ai_test():
    """对指定模型做一次真实的小型提取测试，返回延迟与结果。"""
    data = request.get_json(silent=True) or {}
    model = (data.get('model') or '').strip()
    pool_ids = {m['id'] for m in ai_models.get_pool()}
    if model not in pool_ids:
        return jsonify({'error': f'模型 {model} 不在可用池中'}), 400

    from utils.ai_helper import is_ai_available, MEETING_EXTRACT_PROMPT, _post_json, _strip_think
    if not is_ai_available():
        return jsonify({'error': 'AI 不可用（未配置 Key 或网络不通）'}), 503

    raw = ('关于召开全县安全生产工作会议的通知\n'
           '定于2026年10月28日上午9:00在县政府三楼会议室召开。\n'
           '参会领导：王建国、李海涛\n参会单位：各镇、县应急管理局、县住建局')
    payload = {
        'model': model,
        'messages': [
            {'role': 'system', 'content': MEETING_EXTRACT_PROMPT},
            {'role': 'user', 'content': raw},
        ],
        'temperature': 0.1,
        'stream': False,
    }
    t0 = time.time()
    try:
        status, resp_data = _post_json(payload, 30)
        ms = int((time.time() - t0) * 1000)
        if status != 200:
            err = resp_data[:200].decode('utf-8', 'ignore')
            ai_models.record(model, False, ms, f'HTTP {status}')
            return jsonify({'ok': False, 'ms': ms, 'error': f'HTTP {status}: {err}'}), 200
        body = json.loads(resp_data.decode('utf-8'))
        content = _strip_think(body['choices'][0]['message']['content'].strip())
        if content.startswith('```'):
            content = content.split('\n', 1)[1] if '\n' in content else content[3:]
            if content.rstrip().endswith('```'):
                content = content.rstrip()[:-3]
        if content.lower().startswith('json'):
            content = content[4:].lstrip()
        result = json.loads(content)
        if not isinstance(result, dict):
            ai_models.record(model, False, ms, '返回非 JSON 对象')
            return jsonify({'ok': False, 'ms': ms, 'error': '返回非 JSON 对象'}), 200
        ai_models.record(model, True, ms)
        return jsonify({
            'ok': True, 'ms': ms,
            'title': result.get('title', ''),
            'leaders': result.get('leaders', []),
            'units': result.get('units', []),
        })
    except Exception as e:
        ms = int((time.time() - t0) * 1000)
        ai_models.record(model, False, ms, str(e))
        return jsonify({'ok': False, 'ms': ms, 'error': str(e)}), 200


@meeting_bp.route('/api/ai/refresh', methods=['POST'])
def api_ai_refresh():
    """强制重新拉取平台模型列表。"""
    pool = ai_models.get_pool(force=True)
    return jsonify({'ok': True, 'count': len(pool),
                    'models': [m['id'] for m in pool],
                    'message': f'已刷新，池内 {len(pool)} 个模型'})
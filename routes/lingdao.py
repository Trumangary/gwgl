# -*- coding: utf-8 -*-
from flask import Blueprint, request, render_template, redirect, url_for, flash, jsonify, send_file
import io
import math
import re
from datetime import datetime
from config import DB_PATH
from utils.logger import log_operation
from utils.helpers import get_units
from utils.db import get_connection, close, execute_query, execute_update, insert_with_next_xuhao, insert_guarded
from utils.pagination import get_page_params, calc_total_pages, calc_page_range
from utils.crud import get_by_id, insert_record, update_record, delete_record
from utils.import_export import (
    convert_date, validate_excel_file, read_excel_headers, build_col_idx,
    get_val_by_field, validate_import_data, import_excel_data,
    generate_export_file, generate_template
)
from utils.wenhao_check import find_duplicates, build_tip, make_dup_guard
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment

lingdao_bp = Blueprint('lingdao', __name__, url_prefix='/lingdao')


# ===== 序号生成：仅纸质签有效 =====
def get_next_lingdao_xuhao():
    try:
        result = execute_query(
            "SELECT MAX(xuhao) FROM lingdao_pishi WHERE sign_type = 'paper'",
            fetch_one=True
        )
        return 1 if result is None or result[0] is None else int(result[0]) + 1
    except:
        return 1


def is_electronic_wenhao(wenhao):
    if not wenhao:
        return False
    wenhao_lower = wenhao.lower()
    if wenhao_lower.startswith('db') and len(wenhao) >= 3 and wenhao_lower[2].isdigit():
        return True
    if wenhao_lower.startswith('x') and len(wenhao) >= 2 and wenhao_lower[1].isdigit():
        return True
    if wenhao_lower.startswith('gw') and len(wenhao) >= 3 and wenhao_lower[2].isdigit():
        return True
    return False


def get_sign_type_from_wenhao(wenhao):
    return 'electronic' if is_electronic_wenhao(wenhao) else 'paper'


def get_lingdao_list(conditions, params, page, per_page, sign_type):
    offset = (page - 1) * per_page
    where_clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    count_sql = f"SELECT COUNT(*) FROM lingdao_pishi{where_clause}"
    total_count = execute_query(count_sql, params, fetch_one=True)[0] or 0

    total_pages = calc_total_pages(total_count, per_page)
    if page > total_pages:
        page = total_pages
        offset = (page - 1) * per_page

    order_sql = "ORDER BY created_at DESC, id DESC"

    data_sql = f"""
        SELECT *, sign_type
        FROM lingdao_pishi{where_clause}
        {order_sql}
        LIMIT ? OFFSET ?
    """
    data_params = params + [per_page, offset]
    rows = execute_query(data_sql, data_params, fetch_all=True) or []

    return rows, total_count, page, total_pages


def render_lingdao(sign_type, page_title, page_label):
    query = request.args.get('q', '').strip()
    page, per_page, offset = get_page_params(request.args)

    filter_laiwen = request.args.get('filter_laiwen', '').strip()
    filter_wenhao = request.args.get('filter_wenhao', '').strip()
    filter_content = request.args.get('filter_content', '').strip()
    filter_pishi = request.args.get('filter_pishi', '').strip()

    conditions = []
    params = []

    if query:
        like = f'%{query}%'
        conditions.append("(wenhao LIKE ? OR laiwen_jiguan LIKE ? OR file_content LIKE ? OR lingdao_pishi LIKE ?)")
        params.extend([like, like, like, like])

    if filter_laiwen:
        conditions.append("laiwen_jiguan = ?")
        params.append(filter_laiwen)
    if filter_wenhao:
        conditions.append("wenhao = ?")
        params.append(filter_wenhao)
    if filter_content:
        conditions.append("file_content = ?")
        params.append(filter_content)
    if filter_pishi:
        conditions.append("lingdao_pishi = ?")
        params.append(filter_pishi)

    conditions.append("sign_type = ?")
    params.append(sign_type)

    rows, total_count, page, total_pages = get_lingdao_list(conditions, params, page, per_page, sign_type)

    page_range = calc_page_range(page, total_pages)
    next_xuhao = get_next_lingdao_xuhao() if sign_type == 'paper' else None
    today = datetime.now().strftime('%Y-%m-%d')
    units = get_units()

    return render_template(
        'lingdao.html',
        rows=[dict(row) for row in rows],
        query=query,
        sign_type=sign_type,
        page_title=page_title,
        page_label=page_label,
        total_count=total_count,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        page_range=page_range,
        next_xuhao=next_xuhao,
        today=today,
        units=units,
        filter_laiwen=filter_laiwen,
        filter_wenhao=filter_wenhao,
        filter_content=filter_content,
        filter_pishi=filter_pishi
    )


@lingdao_bp.route('/')
def index():
    return render_lingdao('paper', '📄 领导签批台账', '领导签批')


@lingdao_bp.route('/electronic')
def electronic():
    return render_lingdao('electronic', '💻 电子签批台账', '电子签批')


@lingdao_bp.route('/check_wenhao', methods=['POST'])
def check_wenhao():
    data = request.json
    wenhao = data.get('wenhao', '').strip()
    current_type = data.get('current_type', 'paper')

    if not wenhao:
        return jsonify({'matched': True, 'target_page': current_type, 'message': ''})

    is_electronic = is_electronic_wenhao(wenhao)

    if current_type == 'paper' and is_electronic:
        return jsonify({
            'matched': False,
            'target_page': 'electronic',
            'message': f'文号「{wenhao}」格式为电子签批，是否添加到电子签批台账？'
        })

    if current_type == 'electronic' and not is_electronic:
        return jsonify({
            'matched': False,
            'target_page': 'paper',
            'message': f'文号「{wenhao}」格式为纸质签批，是否添加到领导签批台账？'
        })

    return jsonify({'matched': True, 'target_page': current_type, 'message': ''})


@lingdao_bp.route('/add', methods=['GET', 'POST'])
def add():
    today = datetime.now().strftime('%Y-%m-%d')
    sign_type = request.args.get('type', 'paper')
    if sign_type not in ('paper', 'electronic'):
        sign_type = 'paper'

    if request.method == 'POST':
        sign_type = request.form.get('sign_type', 'paper')
        if sign_type not in ('paper', 'electronic'):
            sign_type = 'paper'

        wenhao = request.form.get('wenhao', '').strip()

        # ===== 文号（电报号）查重 =====
        hits = find_duplicates(wenhao, sign_type)
        if hits:
            flash(f'❌ 文号「{wenhao}」在本台账已存在：{build_tip(hits)}，不能重复添加。', 'error')
            return redirect(url_for('lingdao.index' if sign_type == 'paper' else 'lingdao.electronic'))

        data = {
            'file_time': request.form.get('file_time', today),
            'laiwen_jiguan': request.form.get('laiwen_jiguan', ''),
            'wenhao': wenhao,
            'file_content': request.form.get('file_content', ''),
            'lingdao_pishi': request.form.get('lingdao_pishi', ''),
            'pishi_date': request.form.get('pishi_date', today),
            'sign_type': sign_type
        }
        if sign_type == 'paper':
            # 序号由服务端原子分配；文号查重在同一个写锁事务内复核
            success, new_id, error = insert_with_next_xuhao(
                'lingdao_pishi', data, "sign_type='paper'",
                precheck=make_dup_guard(wenhao, 'paper'))
        else:
            data['xuhao'] = None
            success, new_id, error = insert_guarded(
                'lingdao_pishi', data, precheck=make_dup_guard(wenhao, 'electronic'))
        if success:
            log_operation('新增', new_id, f'签批 #{new_id}', '', request.remote_addr)
            flash('✅ 签批记录已添加', 'success')
        else:
            flash(f'❌ 添加失败：{error}', 'error')
        return redirect(url_for('lingdao.index' if sign_type == 'paper' else 'lingdao.electronic'))

    next_xuhao = get_next_lingdao_xuhao() if sign_type == 'paper' else None
    return render_template('lingdao_edit.html', row=None, today=today, next_xuhao=next_xuhao, sign_type=sign_type)


@lingdao_bp.route('/add_ajax', methods=['POST'])
def add_ajax():
    data = request.json
    if not data:
        return jsonify({'success': False, 'message': '数据为空'}), 400

    if not data.get('laiwen_jiguan') and not data.get('wenhao'):
        return jsonify({'success': False, 'message': '来文机关或文号至少填一项'}), 400

    sign_type = data.get('sign_type', 'paper')
    if sign_type not in ('paper', 'electronic'):
        sign_type = 'paper'

    wenhao = data.get('wenhao', '').strip()

    # ===== 文号（电报号）查重 =====
    hits = find_duplicates(wenhao, sign_type)
    if hits:
        return jsonify({
            'success': False,
            'message': f'文号「{wenhao}」在本台账已存在：{build_tip(hits)}，不能重复添加。'
        }), 400

    insert_data = {
        'file_time': data.get('file_time', ''),
        'laiwen_jiguan': data.get('laiwen_jiguan', ''),
        'wenhao': wenhao,
        'file_content': data.get('file_content', ''),
        'lingdao_pishi': data.get('lingdao_pishi', ''),
        'pishi_date': data.get('pishi_date', ''),
        'sign_type': sign_type
    }

    if sign_type == 'paper':
        # 序号由服务端原子分配；文号查重在同一个写锁事务内复核
        success, new_id, error = insert_with_next_xuhao(
            'lingdao_pishi', insert_data, "sign_type='paper'",
            precheck=make_dup_guard(wenhao, 'paper'))
    else:
        insert_data['xuhao'] = None
        # 电子签批无序号，仍用写锁保证文号查重与插入原子化
        success, new_id, error = insert_guarded(
            'lingdao_pishi', insert_data, precheck=make_dup_guard(wenhao, 'electronic'))
    if success:
        log_operation('新增', new_id, f'{sign_type}签批 #{new_id}', '', request.remote_addr)
        return jsonify({'success': True, 'message': '签批记录已添加', 'id': new_id, 'sign_type': sign_type})
    else:
        return jsonify({'success': False, 'message': error}), 500


@lingdao_bp.route('/edit/<int:id>', methods=['GET', 'POST'])
def edit(id):
    today = datetime.now().strftime('%Y-%m-%d')
    row = get_by_id('lingdao_pishi', id)
    if not row:
        flash('记录不存在', 'error')
        return redirect(url_for('lingdao.index'))

    sign_type = row.get('sign_type', 'paper')

    if request.method == 'POST':
        wenhao = request.form.get('wenhao', '').strip()

        # ===== 文号（电报号）查重：仅当文号发生变化时才查 =====
        # 编辑时如果文号没动（比如只改签批日期、改文件内容），直接放行
        old_wenhao = (row.get('wenhao') or '').strip() if row else ''
        if wenhao != old_wenhao:
            hits = find_duplicates(wenhao, sign_type, exclude_id=id)
            if hits:
                flash(f'❌ 文号「{wenhao}」在本台账已存在：{build_tip(hits)}，不能重复。', 'error')
                return redirect(url_for('lingdao.edit', id=id))

        data = {
            'xuhao': request.form.get('xuhao', ''),
            'file_time': request.form.get('file_time', today),
            'laiwen_jiguan': request.form.get('laiwen_jiguan', ''),
            'wenhao': wenhao,
            'file_content': request.form.get('file_content', ''),
            'lingdao_pishi': request.form.get('lingdao_pishi', ''),
            'pishi_date': request.form.get('pishi_date', today)
        }
        if sign_type == 'electronic':
            data['xuhao'] = None
        success, error = update_record('lingdao_pishi', id, data)
        if success:
            log_operation('编辑', id, f'签批 #{id}', '', request.remote_addr)
            flash('✅ 签批记录已更新', 'success')
        else:
            flash(f'❌ 更新失败：{error}', 'error')
        return redirect(url_for('lingdao.index' if sign_type == 'paper' else 'lingdao.electronic'))

    return render_template('lingdao_edit.html', row=row, today=today, sign_type=sign_type)


@lingdao_bp.route('/delete/<int:id>')
def delete(id):
    row = get_by_id('lingdao_pishi', id)
    if row and row.get('gongwen_id'):
        delete_record('gongwen', row['gongwen_id'])
    success, error = delete_record('lingdao_pishi', id)
    if success:
        log_operation('删除', id, f'签批 #{id}', '', request.remote_addr)
        return jsonify({'success': True, 'message': '已删除 1 条签批记录'})
    else:
        return jsonify({'success': False, 'message': error}), 500


@lingdao_bp.route('/batch_delete', methods=['POST'])
def batch_delete():
    data = request.json
    ids = data.get('ids', [])
    if not ids:
        return jsonify({'success': False, 'message': '请选择要删除的记录'}), 400

    conn = get_connection()
    c = conn.cursor()
    deleted_count = 0
    failed_ids = []
    deleted_details = []

    for record_id in ids:
        try:
            row = c.execute("SELECT laiwen_jiguan, wenhao, gongwen_id FROM lingdao_pishi WHERE id = ?", (record_id,)).fetchone()
            if row:
                if row[2]:
                    c.execute("DELETE FROM gongwen WHERE id = ?", (row[2],))
                c.execute("DELETE FROM lingdao_pishi WHERE id = ?", (record_id,))
                deleted_count += 1
                deleted_details.append(f"{row[0] or '未知'} - {row[1] or '无文号'}")
            else:
                failed_ids.append(record_id)
        except:
            failed_ids.append(record_id)

    conn.commit()
    close(conn)

    log_operation('批量删除', 0, f'批量删除签批 {deleted_count} 条', f'成功{deleted_count}，失败{len(failed_ids)}', request.remote_addr)

    return jsonify({
        'success': True,
        'message': f'成功删除 {deleted_count} 条签批记录' + (f'，{len(failed_ids)} 条失败' if failed_ids else ''),
        'deleted_count': deleted_count,
        'failed_ids': failed_ids,
        'deleted_details': deleted_details
    })


@lingdao_bp.route('/track/<int:id>', methods=['POST'])
def track(id):
    conn = get_connection()
    c = conn.cursor()

    try:
        # 先取写锁：保证「已跟踪判断 → 文号查重 → 插入」全程原子
        c.execute('BEGIN IMMEDIATE')
        lingdao = c.execute("SELECT * FROM lingdao_pishi WHERE id = ?", (id,)).fetchone()
        if not lingdao:
            close(conn)
            return jsonify({'success': False, 'message': '记录不存在'}), 404

        if lingdao['gongwen_id']:
            close(conn)
            return jsonify({'success': False, 'message': '已跟踪到公文追踪台账', 'gongwen_id': lingdao['gongwen_id']}), 400

        # ===== 文号（电报号）查重：查 gongwen + paper + electronic，排除来源那条 =====
        wenhao = (lingdao['wenhao'] or '').strip()
        from_ledger = lingdao['sign_type'] or 'paper'
        hits = find_duplicates(wenhao, 'gongwen', exclude=(from_ledger, id), conn=conn)
        if hits:
            close(conn)
            return jsonify({
                'success': False,
                'message': f'文号「{wenhao}」已存在于：{build_tip(hits)}，不能重复跟踪。'
            }), 400

        max_xuhao = c.execute("SELECT MAX(xuhao) FROM gongwen").fetchone()[0]
        next_xuhao = (max_xuhao + 1) if max_xuhao else 1

        c.execute('''
            INSERT INTO gongwen (
                xuhao, file_time, laiwen_jiguan, wenhao, file_content,
                lingdao_pishi, pishi_date, zhuangtai, source_lingdao_id,
                yici_yaozhang, erci_yaozhang
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        ''', (
            next_xuhao,
            lingdao['file_time'],
            lingdao['laiwen_jiguan'],
            lingdao['wenhao'],
            lingdao['file_content'],
            lingdao['lingdao_pishi'],
            lingdao['pishi_date'],
            '推进中',
            id,
            '',
            ''
        ))
        gongwen_id = c.lastrowid

        c.execute("UPDATE lingdao_pishi SET gongwen_id = ? WHERE id = ?", (gongwen_id, id))
        conn.commit()
        close(conn)

        log_operation('跟踪', gongwen_id, f'从签批 #{id} 跟踪到公文 #{gongwen_id}', '', request.remote_addr)
        return jsonify({'success': True, 'message': '已跟踪到公文追踪台账', 'gongwen_id': gongwen_id})

    except Exception as e:
        conn.rollback()
        close(conn)
        return jsonify({'success': False, 'message': str(e)}), 500


@lingdao_bp.route('/untrack/<int:id>', methods=['POST'])
def untrack(id):
    conn = get_connection()
    c = conn.cursor()

    try:
        lingdao = c.execute("SELECT * FROM lingdao_pishi WHERE id = ?", (id,)).fetchone()
        if not lingdao:
            close(conn)
            return jsonify({'success': False, 'message': '记录不存在'}), 404

        if not lingdao['gongwen_id']:
            close(conn)
            return jsonify({'success': False, 'message': '未跟踪到任何公文'}), 400

        gongwen_id = lingdao['gongwen_id']
        c.execute("DELETE FROM gongwen WHERE id = ?", (gongwen_id,))
        c.execute("UPDATE lingdao_pishi SET gongwen_id = NULL WHERE id = ?", (id,))
        conn.commit()
        close(conn)

        log_operation('撤销跟踪', id, f'撤销签批 #{id} 的跟踪', f'删除公文 #{gongwen_id}', request.remote_addr)
        return jsonify({'success': True, 'message': '已撤销跟踪'})

    except Exception as e:
        conn.rollback()
        close(conn)
        return jsonify({'success': False, 'message': str(e)}), 500


@lingdao_bp.route('/export')
def export():
    from utils.db import execute_query

    rows = execute_query("SELECT * FROM lingdao_pishi ORDER BY sign_type, created_at DESC", fetch_all=True) or []

    wb = Workbook()
    ws = wb.active
    ws.title = '签批台账'

    headers = ['类型', '序号', '文件时间', '来文机关', '文号', '文件内容', '领导签批', '签批日期', '跟踪状态']
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')

    for row in rows:
        row_dict = dict(row)
        track_status = '已跟踪' if row_dict.get('gongwen_id') else '未跟踪'
        sign_type_label = '电子签批' if row_dict.get('sign_type') == 'electronic' else '纸质签批'
        ws.append([
            sign_type_label,
            row_dict.get('xuhao', ''),
            row_dict.get('file_time', ''),
            row_dict.get('laiwen_jiguan', ''),
            row_dict.get('wenhao', ''),
            row_dict.get('file_content', ''),
            row_dict.get('lingdao_pishi', ''),
            row_dict.get('pishi_date', ''),
            track_status
        ])

    for col in ws.columns:
        max_len = 0
        for cell in col:
            if cell.value and len(str(cell.value)) > max_len:
                max_len = len(str(cell.value))
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 30)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    log_operation('导出', 0, '导出签批台账', '', request.remote_addr)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'签批台账_{datetime.now().strftime("%Y%m%d")}.xlsx'
    )


@lingdao_bp.route('/import', methods=['POST'])
def import_excel():
    """原有的导入路由（保留，用于兼容）"""
    file = request.files.get('file')
    valid, result = validate_excel_file(file)
    if not valid:
        flash(f'❌ {result}', 'error')
        return redirect(url_for('other.index'))

    ws = result
    headers = read_excel_headers(ws)

    if not headers:
        flash('❌ Excel 文件为空或格式不正确', 'error')
        return redirect(url_for('other.index'))

    field_map = {
        'xuhao': '序号',
        'file_time': '文件时间',
        'laiwen_jiguan': '来文机关',
        'wenhao': '文号',
        'file_content': '文件内容',
        'lingdao_pishi': '领导批示',
        'pishi_date': '签批日期',
        'zhuangtai': '状态',
        'beizhu': '备注'
    }

    col_idx = build_col_idx(headers, {'登记时间': '签批日期'})

    def get_val(field, row_data):
        return get_val_by_field(field, row_data, {f: i for i, f in enumerate(headers, start=1)})

    validation_rules = {
        'required': ['文件内容', '领导批示'],
        'at_least_one': ['来文机关', '文号'],
        'date_fields': ['文件时间', '签批日期'],
        'status_field': '状态'
    }
    allowed_status = ['已签批', '待签批', '已退回']

    errors = validate_import_data(ws, col_idx, get_val, field_map, validation_rules, allowed_status)

    if errors:
        error_msgs = [f"第{e['row']}行（{e['data'].get('来文机关', '-')} - {e['data'].get('文号', '-')}）：{'; '.join(e['errors'])}" for e in errors[:10]]
        if len(errors) > 10:
            error_msgs.append(f"……还有 {len(errors) - 10} 行有错误")
        flash(f'❌ 导入校验失败，共 {len(errors)} 行有错误，未导入任何数据。\n' + '\n'.join(error_msgs), 'error')
        return redirect(url_for('other.index'))

    success_count = import_excel_data(
        ws, col_idx, field_map, 'lingdao_pishi', get_val,
        allowed_status=allowed_status, status_field='状态', default_status='待签批'
    )

    log_operation('导入', 0, f'导入签批 {success_count} 条', f'成功{success_count}条', request.remote_addr)
    flash(f'✅ 导入成功：{success_count} 条记录', 'success')
    return redirect(url_for('other.index'))


# ===== 按签批类型导入 =====
@lingdao_bp.route('/import/<sign_type>', methods=['POST'])
def import_excel_by_type(sign_type):
    """按签批类型导入（paper 或 electronic），带文号查重"""
    if sign_type not in ('paper', 'electronic'):
        flash('❌ 无效的签批类型', 'error')
        return redirect(url_for('other.index'))

    file = request.files.get('file')
    valid, result = validate_excel_file(file)
    if not valid:
        flash(f'❌ {result}', 'error')
        return redirect(url_for('other.index'))

    ws = result
    headers = read_excel_headers(ws)

    if not headers:
        flash('❌ Excel 文件为空或格式不正确', 'error')
        return redirect(url_for('other.index'))

    field_map = {
        'xuhao': '序号',
        'file_time': '文件时间',
        'laiwen_jiguan': '来文机关',
        'wenhao': '文号',
        'file_content': '文件内容',
        'lingdao_pishi': '领导批示',
        'pishi_date': '签批日期',
        'zhuangtai': '状态',
        'beizhu': '备注'
    }

    col_idx = build_col_idx(headers, {'登记时间': '签批日期'})

    def get_val(field, row_data):
        return get_val_by_field(field, row_data, {f: i for i, f in enumerate(headers, start=1)})

    validation_rules = {
        'required': ['文件内容', '领导批示'],
        'at_least_one': ['来文机关', '文号'],
        'date_fields': ['文件时间', '签批日期'],
        'status_field': '状态'
    }
    allowed_status = ['已签批', '待签批', '已退回']

    errors = validate_import_data(ws, col_idx, get_val, field_map, validation_rules, allowed_status)

    if errors:
        error_msgs = [f"第{e['row']}行（{e['data'].get('来文机关', '-')} - {e['data'].get('文号', '-')}）：{'; '.join(e['errors'])}" for e in errors[:10]]
        if len(errors) > 10:
            error_msgs.append(f"……还有 {len(errors) - 10} 行有错误")
        flash(f'❌ 导入校验失败，共 {len(errors)} 行有错误，未导入任何数据。\n' + '\n'.join(error_msgs), 'error')
        return redirect(url_for('other.index'))

    conn = get_connection()
    c = conn.cursor()
    # BEGIN IMMEDIATE：导入期间独占写锁，避免与在线新增产生序号/文号冲突
    conn.execute('BEGIN IMMEDIATE')
    success = 0
    dup_skipped = 0       # 文号重复跳过
    dup_details = []

    for row_idx, row_data in enumerate(ws.iter_rows(min_row=2, values_only=True), start=2):
        if all(cell is None or str(cell).strip() == '' for cell in row_data):
            continue

        row_values = {}
        for field in field_map.values():
            row_values[field] = get_val(field, row_data)

        if not row_values.get('来文机关') and not row_values.get('文号'):
            continue

        # ===== 文号查重（本台账内）=====
        wenhao_val = (row_values.get('文号') or '').strip()
        if wenhao_val:
            hits = find_duplicates(wenhao_val, sign_type)
            if hits:
                dup_skipped += 1
                if len(dup_details) < 10:
                    dup_details.append(f"第{row_idx}行 文号「{wenhao_val}」")
                continue

        status_val = row_values.get('状态')
        if status_val and status_val in allowed_status:
            row_values['状态'] = status_val
        else:
            row_values['状态'] = '待签批'

        for field in ['文件时间', '签批日期']:
            if field in row_values and row_values[field]:
                row_values[field] = convert_date(row_values[field])

        insert_data = {}
        for db_field, excel_field in field_map.items():
            if excel_field in row_values:
                insert_data[db_field] = row_values[excel_field]

        insert_data['sign_type'] = sign_type

        # ===== 序号归一化：电子签批无序号；纸质签批空号/重号自动顺延 =====
        if sign_type == 'electronic':
            insert_data['xuhao'] = None
        else:
            raw_xuhao = str(insert_data.get('xuhao') or '').strip()
            xv = None
            try:
                xv = int(float(raw_xuhao)) if raw_xuhao else None
            except ValueError:
                xv = None
            if xv is not None:
                taken = c.execute(
                    "SELECT 1 FROM lingdao_pishi WHERE sign_type='paper' AND xuhao = ?",
                    (xv,)).fetchone()
                if taken:
                    xv = None
            if xv is None:
                mx = c.execute(
                    "SELECT MAX(xuhao) FROM lingdao_pishi WHERE sign_type='paper'").fetchone()[0]
                xv = (int(mx) + 1) if mx else 1
            insert_data['xuhao'] = xv

        try:
            fields = ', '.join(insert_data.keys())
            placeholders = ', '.join(['?'] * len(insert_data))
            sql = f"INSERT INTO lingdao_pishi ({fields}) VALUES ({placeholders})"
            c.execute(sql, list(insert_data.values()))
            success += 1
        except Exception as e:
            print(f"导入错误: {e}")
            pass

    conn.commit()
    close(conn)

    log_operation('导入', 0, f'导入{sign_type}签批 {success} 条', f'成功{success}条，跳过重复{dup_skipped}条', request.remote_addr)
    msg = f'✅ 导入成功：{success} 条记录'
    if dup_skipped:
        msg += f'，跳过重复文号 {dup_skipped} 条'
    flash(msg, 'success' if dup_skipped == 0 else 'warning')
    if dup_details:
        flash('⚠️ 重复跳过明细（最多显示10条）：\n' + '\n'.join(dup_details), 'warning')
    return redirect(url_for('other.index'))


@lingdao_bp.route('/download_template')
def download_template():
    headers = ['序号', '文件时间', '来文机关', '文号', '文件内容', '领导批示', '签批日期', '状态', '备注']
    sample_data = [1, '2026-09-01', '市发改委', '发改〔2026〕1号', '关于XX项目建设的请示', '拟同意，请财政局落实资金。', '2026-09-02', '已签批', '']
    output = generate_template(headers, sample_data, '签批模板')
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name='签批导入模板.xlsx'
    )


@lingdao_bp.route('/download_template/<sign_type>')
def download_template_by_type(sign_type):
    """按签批类型下载导入模板（领导签批 / 电子签批）"""
    if sign_type not in ('paper', 'electronic'):
        flash('❌ 无效的签批类型', 'error')
        return redirect(url_for('other.index'))

    headers = ['序号', '文件时间', '来文机关', '文号', '文件内容', '领导批示', '签批日期', '状态', '备注']
    if sign_type == 'electronic':
        sample_data = [1, '2026-09-01', '市发改委', 'db2026001', '关于XX项目建设的请示', '拟同意，请财政局落实资金。', '2026-09-02', '已签批', '']
        sheet_title = '电子签批模板'
        file_name = '电子签批导入模板.xlsx'
    else:
        sample_data = [1, '2026-09-01', '市发改委', '发改〔2026〕1号', '关于XX项目建设的请示', '拟同意，请财政局落实资金。', '2026-09-02', '已签批', '']
        sheet_title = '纸质签批模板'
        file_name = '领导签批导入模板.xlsx'
    output = generate_template(headers, sample_data, sheet_title)
    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=file_name
    )


@lingdao_bp.route('/export/<sign_type>')
def export_by_type(sign_type):
    """按签批类型导出（领导签批 / 电子签批）"""
    from utils.db import execute_query

    if sign_type not in ('paper', 'electronic'):
        flash('❌ 无效的签批类型', 'error')
        return redirect(url_for('other.index'))

    rows = execute_query("SELECT * FROM lingdao_pishi WHERE sign_type = ? ORDER BY created_at DESC",
                         (sign_type,), fetch_all=True) or []

    page_label = '电子签批台账' if sign_type == 'electronic' else '领导签批台账'

    wb = Workbook()
    ws = wb.active
    ws.title = page_label

    headers = ['类型', '序号', '文件时间', '来文机关', '文号', '文件内容', '领导签批', '签批日期', '跟踪状态']
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')

    for row in rows:
        row_dict = dict(row)
        track_status = '已跟踪' if row_dict.get('gongwen_id') else '未跟踪'
        sign_type_label = '电子签批' if row_dict.get('sign_type') == 'electronic' else '纸质签批'
        ws.append([
            sign_type_label,
            row_dict.get('xuhao', ''),
            row_dict.get('file_time', ''),
            row_dict.get('laiwen_jiguan', ''),
            row_dict.get('wenhao', ''),
            row_dict.get('file_content', ''),
            row_dict.get('lingdao_pishi', ''),
            row_dict.get('pishi_date', ''),
            track_status
        ])

    for col in ws.columns:
        max_len = 0
        for cell in col:
            if cell.value and len(str(cell.value)) > max_len:
                max_len = len(str(cell.value))
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 30)

    output = io.BytesIO()
    wb.save(output)
    output.seek(0)

    log_operation('导出', 0, f'导出{page_label}', '', request.remote_addr)

    return send_file(
        output,
        mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        as_attachment=True,
        download_name=f'{page_label}_{datetime.now().strftime("%Y%m%d")}.xlsx'
    )


# ===== 签批规律分析页（结构示例，数据为演示占位） =====
@lingdao_bp.route('/rules')
def rules():
    """签批规律分析页：结构示例，待填入实际分析数据"""
    return render_template('lingdao_rules.html')

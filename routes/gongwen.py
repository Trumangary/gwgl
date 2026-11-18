# -*- coding: utf-8 -*-
from flask import Blueprint, request, render_template, redirect, url_for, send_from_directory, jsonify, flash
import os
import json
from datetime import datetime
from config import DB_PATH, UPLOAD_FOLDER
from utils.helpers import get_units, get_departments, get_next_xuhao, save_attachment, delete_attachment_file, get_file_size, calculate_reminder_colors, split_batch_input
from utils.pinyin_util import build_pinyin_maps
from utils.logger import log_operation
from utils.db import get_connection, close, execute_query, execute_update, insert_with_next_xuhao
from utils.pagination import get_page_params, calc_total_pages, calc_page_range
from utils.crud import get_by_id, insert_record, update_record, delete_record
from utils.wenhao_check import find_duplicates, build_tip, make_dup_guard

gongwen_bp = Blueprint('gongwen', __name__, url_prefix='/gongwen')


@gongwen_bp.route('/')
def index():
    # 获取请求参数
    query = request.args.get('q', '').strip()
    status_filter = request.args.get('status', '').strip()
    highlight_id = request.args.get('highlight', '').strip()

    page, per_page, offset = get_page_params(request.args)

    filter_laiwen = request.args.get('filter_laiwen', '').strip()
    filter_wenhao = request.args.get('filter_wenhao', '').strip()
    filter_content = request.args.get('filter_content', '').strip()
    filter_pishi = request.args.get('filter_pishi', '').strip()
    filter_dept = request.args.get('filter_dept', '').strip()
    filter_yici = request.args.get('filter_yici', '').strip()
    filter_erci = request.args.get('filter_erci', '').strip()

    conditions = []
    params = []

    if query:
        like = f'%{query}%'
        conditions.append("(wenhao LIKE ? OR laiwen_jiguan LIKE ? OR file_content LIKE ?)")
        params.extend([like, like, like])

    if status_filter:
        conditions.append("zhuangtai = ?")
        params.append(status_filter)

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
    if filter_dept:
        conditions.append("zeren_bumen LIKE ?")
        params.append(f'%{filter_dept}%')
    if filter_yici:
        conditions.append("yici_yaozhang = ?")
        params.append(filter_yici)
    if filter_erci:
        conditions.append("erci_yaozhang = ?")
        params.append(filter_erci)

    where_clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    count_sql = f"SELECT COUNT(*) FROM gongwen{where_clause}"
    total_count = execute_query(count_sql, params, fetch_one=True)[0] or 0

    total_pages = calc_total_pages(total_count, per_page)
    if page > total_pages:
        page = total_pages

    data_sql = f"""
        SELECT * FROM gongwen{where_clause}
        ORDER BY id DESC
        LIMIT ? OFFSET ?
    """
    data_params = params + [per_page, offset]
    rows = execute_query(data_sql, data_params, fetch_all=True) or []

    result = []
    for row in rows:
        row = dict(row)
        yici_color, erci_color = calculate_reminder_colors(row)
        row['yici_color'] = yici_color
        row['erci_color'] = erci_color
        if row.get('attachment_path'):
            filepath = os.path.join(UPLOAD_FOLDER, row['attachment_path'])
            row['file_size'] = get_file_size(filepath)
        else:
            row['file_size'] = ''
        result.append(row)

    status_counts = {
        '全部': execute_query("SELECT COUNT(*) FROM gongwen", fetch_one=True)[0] or 0
    }
    for status in ['已办结', '推进中', '存在问题', '忽略']:
        count = execute_query("SELECT COUNT(*) FROM gongwen WHERE zhuangtai = ?", (status,), fetch_one=True)[0] or 0
        status_counts[status] = count

    page_range = calc_page_range(page, total_pages)
    today = datetime.now().strftime('%Y-%m-%d')
    next_xuhao = get_next_xuhao()
    units = get_units()
    departments = get_departments()
    pinyin_map, full_pinyin_map = build_pinyin_maps(units + departments)

    return render_template(
        'index.html',
        rows=result,
        query=query,
        status_filter=status_filter,
        status_counts=status_counts,
        highlight_id=highlight_id,
        today=today,
        next_xuhao=next_xuhao,
        units=units,
        departments=departments,
        total_count=total_count,
        page=page,
        per_page=per_page,
        total_pages=total_pages,
        page_range=page_range,
        pinyin_map=pinyin_map,
        full_pinyin_map=full_pinyin_map,
        filter_laiwen=filter_laiwen,
        filter_wenhao=filter_wenhao,
        filter_content=filter_content,
        filter_pishi=filter_pishi,
        filter_dept=filter_dept,
        filter_yici=filter_yici,
        filter_erci=filter_erci
    )


@gongwen_bp.route('/add_ajax', methods=['POST'])
def add_ajax():
    try:
        laiwen_jiguan = request.form.get('laiwen_jiguan', '').strip()
        zeren_bumen = request.form.get('zeren_bumen', '').strip()
        source_lingdao_id = request.form.get('source_lingdao_id', '').strip()
        wenhao = request.form.get('wenhao', '').strip()

        # ===== 文号（电报号）查重 =====
        hits = find_duplicates(wenhao, 'gongwen')
        if hits:
            return jsonify({
                'success': False,
                'message': f'文号「{wenhao}」已存在：{build_tip(hits)}，不能重复添加。'
            }), 400

        if laiwen_jiguan:
            try:
                execute_update("INSERT OR IGNORE INTO laiwen_jiguan (name) VALUES (?)", (laiwen_jiguan,))
            except:
                pass

        if zeren_bumen:
            dept_list = split_batch_input(zeren_bumen)
            try:
                for dept in dept_list:
                    execute_update("INSERT OR IGNORE INTO zeren_bumen (name) VALUES (?)", (dept,))
            except:
                pass

        file = request.files.get('attachment')
        attachment_name, attachment_path = save_attachment(file, UPLOAD_FOLDER)

        today = datetime.now().strftime('%Y-%m-%d')
        try:
            source_id = int(source_lingdao_id) if source_lingdao_id else None
        except:
            source_id = None

        data = {
            'file_time': request.form.get('file_time', today),
            'laiwen_jiguan': laiwen_jiguan,
            'wenhao': wenhao,
            'file_content': request.form.get('file_content', ''),
            'lingdao_pishi': request.form.get('lingdao_pishi', ''),
            'pishi_date': request.form.get('pishi_date', today),
            'zhuangtai': request.form.get('zhuangtai', '推进中'),
            'zeren_bumen': zeren_bumen,
            'yici_yaozhang': request.form.get('yici_yaozhang', ''),
            'erci_yaozhang': request.form.get('erci_yaozhang', ''),
            'beizhu': request.form.get('beizhu', ''),
            'source_lingdao_id': source_id,
            'attachment_name': attachment_name,
            'attachment_path': attachment_path
        }

        # 序号由服务端原子分配；文号查重在同一个写锁事务内复核
        success, new_id, error = insert_with_next_xuhao(
            'gongwen', data, precheck=make_dup_guard(wenhao, 'gongwen'))

        if success:
            target_desc = f'公文 #{new_id}'
            if laiwen_jiguan:
                target_desc += f' ({laiwen_jiguan})'
            log_operation('新增', new_id, target_desc, '', request.remote_addr)
            next_xuhao = get_next_xuhao()
            return jsonify({
                'success': True,
                'message': '公文已添加',
                'data': {'id': new_id, **data},
                'next_xuhao': next_xuhao
            })
        else:
            return jsonify({'success': False, 'message': error}), 500

    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@gongwen_bp.route('/add', methods=['GET', 'POST'])
def add():
    units = get_units()
    departments = get_departments()
    next_xuhao = get_next_xuhao()
    today = datetime.now().strftime('%Y-%m-%d')
    pinyin_map, full_pinyin_map = build_pinyin_maps(units + departments)

    if request.method == 'POST':
        laiwen_jiguan = request.form.get('laiwen_jiguan', '').strip()
        zeren_bumen = request.form.get('zeren_bumen', '').strip()
        wenhao = request.form.get('wenhao', '').strip()

        # ===== 文号（电报号）查重 =====
        hits = find_duplicates(wenhao, 'gongwen')
        if hits:
            flash(f'❌ 文号「{wenhao}」已存在：{build_tip(hits)}，不能重复添加。', 'error')
            return redirect(url_for('gongwen.add'))

        if laiwen_jiguan:
            try:
                execute_update("INSERT OR IGNORE INTO laiwen_jiguan (name) VALUES (?)", (laiwen_jiguan,))
            except:
                pass

        if zeren_bumen:
            dept_list = split_batch_input(zeren_bumen)
            try:
                for dept in dept_list:
                    execute_update("INSERT OR IGNORE INTO zeren_bumen (name) VALUES (?)", (dept,))
            except:
                pass

        file = request.files.get('attachment')
        attachment_name, attachment_path = save_attachment(file, UPLOAD_FOLDER)

        data = {
            'file_time': request.form.get('file_time', today),
            'laiwen_jiguan': laiwen_jiguan,
            'wenhao': wenhao,
            'file_content': request.form.get('file_content', ''),
            'lingdao_pishi': request.form.get('lingdao_pishi', ''),
            'pishi_date': request.form.get('pishi_date', today),
            'zhuangtai': request.form.get('zhuangtai', '推进中'),
            'zeren_bumen': zeren_bumen,
            'yici_yaozhang': request.form.get('yici_yaozhang', ''),
            'erci_yaozhang': request.form.get('erci_yaozhang', ''),
            'beizhu': request.form.get('beizhu', ''),
            'source_lingdao_id': None,
            'attachment_name': attachment_name,
            'attachment_path': attachment_path
        }

        # 序号一律由服务端原子分配：表单预填值不可信（多人同时打开新增页会拿到同一序号）
        try:
            success, new_id, error = insert_with_next_xuhao(
                'gongwen', data, precheck=make_dup_guard(wenhao, 'gongwen'))
            if success:
                target_desc = f'公文 #{new_id}'
                if laiwen_jiguan:
                    target_desc += f' ({laiwen_jiguan})'
                log_operation('新增', new_id, target_desc, '', request.remote_addr)
                flash('✅ 公文已添加', 'success')
            else:
                flash(f'❌ 保存失败：{error}', 'error')
        except Exception as e:
            flash(f'❌ 保存失败：{e}', 'error')

        return redirect(url_for('gongwen.index'))

    return render_template(
        'edit.html',
        row=None,
        units=units,
        departments=departments,
        next_xuhao=next_xuhao,
        today=today,
        pinyin_map=pinyin_map,
        full_pinyin_map=full_pinyin_map
    )


@gongwen_bp.route('/edit/<int:id>', methods=['GET', 'POST'])
def edit(id):
    units = get_units()
    departments = get_departments()
    today = datetime.now().strftime('%Y-%m-%d')
    pinyin_map, full_pinyin_map = build_pinyin_maps(units + departments)
    row = get_by_id('gongwen', id)

    if request.method == 'POST':
        old_data = row.copy() if row else None
        laiwen_jiguan = request.form.get('laiwen_jiguan', '').strip()
        zeren_bumen = request.form.get('zeren_bumen', '').strip()
        wenhao = request.form.get('wenhao', '').strip()

        # ===== 文号（电报号）查重：仅当文号发生变化时才查 =====
        # 编辑时如果文号没动（比如只改状态、改二次要账），直接放行，避免被历史重复数据拦截
        old_wenhao = (row.get('wenhao') or '').strip() if row else ''
        if wenhao != old_wenhao:
            hits = find_duplicates(wenhao, 'gongwen', exclude_id=id)
            if hits:
                flash(f'❌ 文号「{wenhao}」已存在：{build_tip(hits)}，不能重复。', 'error')
                return redirect(url_for('gongwen.edit', id=id))

        # ===== 序号重复校验（编辑时）=====
        xuhao_in = (request.form.get('xuhao') or '').strip()
        if xuhao_in and str(xuhao_in) != str(row.get('xuhao') or ''):
            dup = execute_query("SELECT id FROM gongwen WHERE xuhao = ? AND id != ?",
                                (xuhao_in, id), fetch_one=True)
            if dup:
                flash(f'❌ 序号 {xuhao_in} 已被其他记录占用，未保存。', 'error')
                return redirect(url_for('gongwen.edit', id=id))

        if laiwen_jiguan:
            try:
                execute_update("INSERT OR IGNORE INTO laiwen_jiguan (name) VALUES (?)", (laiwen_jiguan,))
            except:
                pass

        if zeren_bumen:
            dept_list = split_batch_input(zeren_bumen)
            try:
                for dept in dept_list:
                    execute_update("INSERT OR IGNORE INTO zeren_bumen (name) VALUES (?)", (dept,))
            except:
                pass

        file = request.files.get('attachment')
        if file and file.filename:
            if row and row.get('attachment_path'):
                delete_attachment_file(row['attachment_path'], UPLOAD_FOLDER)
            attachment_name, attachment_path = save_attachment(file, UPLOAD_FOLDER)
        else:
            attachment_name = row.get('attachment_name') if row else None
            attachment_path = row.get('attachment_path') if row else None

        data = {
            'xuhao': xuhao_in or (row.get('xuhao') if row else ''),
            'file_time': request.form.get('file_time', today),
            'laiwen_jiguan': laiwen_jiguan,
            'wenhao': wenhao,
            'file_content': request.form.get('file_content', ''),
            'lingdao_pishi': request.form.get('lingdao_pishi', ''),
            'pishi_date': request.form.get('pishi_date', today),
            'zhuangtai': request.form.get('zhuangtai', '推进中'),
            'zeren_bumen': zeren_bumen,
            'yici_yaozhang': request.form.get('yici_yaozhang', ''),
            'erci_yaozhang': request.form.get('erci_yaozhang', ''),
            'beizhu': request.form.get('beizhu', ''),
            'attachment_name': attachment_name,
            'attachment_path': attachment_path
        }

        success, error = update_record('gongwen', id, data)

        if success:
            if old_data:
                changes = {}
                for key in ['xuhao', 'file_time', 'laiwen_jiguan', 'wenhao', 'file_content',
                           'lingdao_pishi', 'pishi_date', 'zhuangtai', 'zeren_bumen',
                           'yici_yaozhang', 'erci_yaozhang', 'beizhu']:
                    old_val = old_data.get(key, '') or ''
                    new_val = data.get(key, '') or ''
                    if str(old_val) != str(new_val):
                        changes[key] = f'{old_val}→{new_val}'
                if changes:
                    detail = {'changes': changes, 'old_data': old_data}
                    log_operation('编辑', id, f'公文 #{id}', detail, request.remote_addr)
            flash('✅ 公文已更新', 'success')
        else:
            flash(f'❌ 更新失败：{error}', 'error')

        return redirect(url_for('gongwen.index'))

    if row:
        yici_color, erci_color = calculate_reminder_colors(row)
        row['yici_color'] = yici_color
        row['erci_color'] = erci_color
        if row.get('attachment_path'):
            filepath = os.path.join(UPLOAD_FOLDER, row['attachment_path'])
            row['file_size'] = get_file_size(filepath)
        else:
            row['file_size'] = ''

    return render_template(
        'edit.html',
        row=row,
        units=units,
        departments=departments,
        next_xuhao=row.get('xuhao', 1) if row else 1,
        today=today,
        pinyin_map=pinyin_map,
        full_pinyin_map=full_pinyin_map
    )


@gongwen_bp.route('/delete/<int:id>')
def delete(id):
    try:
        row = get_by_id('gongwen', id)
        if row and row.get('attachment_path'):
            delete_attachment_file(row['attachment_path'], UPLOAD_FOLDER)
        success, error = delete_record('gongwen', id)
        if success:
            log_operation('删除', id, f'公文 #{id}', '', request.remote_addr)
            return jsonify({'success': True, 'message': '已删除 1 条公文'})
        else:
            return jsonify({'success': False, 'message': error}), 500
    except Exception as e:
        return jsonify({'success': False, 'message': str(e)}), 500


@gongwen_bp.route('/batch_delete', methods=['POST'])
def batch_delete():
    data = request.json
    ids = data.get('ids', [])

    if not ids:
        return jsonify({'success': False, 'message': '请选择要删除的记录'}), 400

    deleted_count = 0
    failed_ids = []
    deleted_details = []

    conn = get_connection()
    c = conn.cursor()

    for record_id in ids:
        try:
            row = c.execute("SELECT laiwen_jiguan, wenhao, attachment_path FROM gongwen WHERE id = ?", (record_id,)).fetchone()
            if row:
                if row[2]:
                    delete_attachment_file(row[2], UPLOAD_FOLDER)
                c.execute("DELETE FROM gongwen WHERE id = ?", (record_id,))
                deleted_count += 1
                deleted_details.append(f"{row[0] or '未知'} - {row[1] or '无文号'}")
            else:
                failed_ids.append(record_id)
        except:
            failed_ids.append(record_id)

    conn.commit()
    close(conn)

    log_operation('批量删除', 0, f'批量删除公文 {deleted_count} 条', f'成功{deleted_count}，失败{len(failed_ids)}', request.remote_addr)

    return jsonify({
        'success': True,
        'message': f'成功删除 {deleted_count} 条公文' + (f'，{len(failed_ids)} 条失败' if failed_ids else ''),
        'deleted_count': deleted_count,
        'failed_ids': failed_ids,
        'deleted_details': deleted_details
    })


@gongwen_bp.route('/delete_attachment/<int:id>')
def delete_attachment(id):
    try:
        row = get_by_id('gongwen', id)
        if row and row.get('attachment_path'):
            delete_attachment_file(row['attachment_path'], UPLOAD_FOLDER)
            update_record('gongwen', id, {'attachment_name': None, 'attachment_path': None})
            log_operation('编辑', id, f'公文 #{id}', '删除附件', request.remote_addr)
            flash('✅ 附件已删除', 'success')
        else:
            flash('⚠️ 未找到附件', 'warning')
    except:
        flash('❌ 删除附件失败', 'error')
    return redirect(request.referrer or url_for('gongwen.index'))


@gongwen_bp.route('/download/<filename>')
def download(filename):
    log_operation('导出', 0, f'下载附件: {filename}', '', request.remote_addr)
    return send_from_directory(UPLOAD_FOLDER, filename, as_attachment=True)
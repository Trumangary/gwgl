# -*- coding: utf-8 -*-
from flask import Blueprint, render_template, request, jsonify
import sqlite3
import json
from config import DB_PATH
from utils.logger import log_operation

logs_bp = Blueprint('logs', __name__, url_prefix='/logs')


@logs_bp.route('/')
def index():
    return render_template('logs.html')


@logs_bp.route('/api/list')
def api_list():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    start_date = request.args.get('start_date', '')
    end_date = request.args.get('end_date', '')
    op_type = request.args.get('op_type', '')
    keyword = request.args.get('keyword', '').strip()
    
    if page < 1:
        page = 1
    
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    conditions = []
    params = []
    if start_date:
        conditions.append("date(op_time) >= ?")
        params.append(start_date)
    if end_date:
        conditions.append("date(op_time) <= ?")
        params.append(end_date)
    if op_type:
        conditions.append("op_type = ?")
        params.append(op_type)
    if keyword:
        conditions.append("(target_desc LIKE ? OR op_detail LIKE ?)")
        params.append(f'%{keyword}%')
        params.append(f'%{keyword}%')
    
    where_clause = ' WHERE ' + ' AND '.join(conditions) if conditions else ''
    
    count_sql = f"SELECT COUNT(*) FROM operation_log{where_clause}"
    total = c.execute(count_sql, params).fetchone()[0]
    
    offset = (page - 1) * per_page
    data_sql = f"""
        SELECT * FROM operation_log{where_clause}
        ORDER BY id DESC
        LIMIT ? OFFSET ?
    """
    rows = c.execute(data_sql, params + [per_page, offset]).fetchall()
    conn.close()
    
    logs = []
    for row in rows:
        log = dict(row)
        if log.get('op_detail'):
            try:
                log['op_detail'] = json.loads(log['op_detail'])
            except:
                pass
        logs.append(log)
    
    total_pages = (total + per_page - 1) // per_page if total > 0 else 1
    if page > total_pages:
        page = total_pages
    
    return jsonify({
        'logs': logs,
        'total': total,
        'page': page,
        'per_page': per_page,
        'total_pages': total_pages
    })


@logs_bp.route('/api/detail/<int:log_id>')
def api_detail(log_id):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    row = c.execute("SELECT * FROM operation_log WHERE id = ?", (log_id,)).fetchone()
    conn.close()
    if not row:
        return jsonify({'error': '日志不存在'}), 404
    
    log = dict(row)
    if log.get('op_detail'):
        try:
            log['op_detail'] = json.loads(log['op_detail'])
        except:
            pass
    return jsonify(log)


@logs_bp.route('/api/restore/<int:log_id>')
def api_restore(log_id):
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    log = c.execute("SELECT * FROM operation_log WHERE id = ?", (log_id,)).fetchone()
    if not log:
        conn.close()
        return jsonify({'error': '日志不存在'})
    
    op_type = log['op_type']
    if op_type not in ['编辑', '删除']:
        conn.close()
        return jsonify({'error': '该操作不支持还原'})
    
    detail = log['op_detail']
    if detail:
        try:
            detail = json.loads(detail)
        except:
            detail = {}
    else:
        conn.close()
        return jsonify({'error': '日志中无历史数据'})
    
    if op_type == '编辑':
        old_data = detail.get('old_data')
        if not old_data:
            conn.close()
            return jsonify({'error': '日志中无历史数据'})
        
        target_id = log['target_id']
        if not target_id:
            conn.close()
            return jsonify({'error': '无关联目标ID'})
        
        existing = c.execute("SELECT id FROM gongwen WHERE id = ?", (target_id,)).fetchone()
        if not existing:
            conn.close()
            return jsonify({'error': '目标记录已不存在，无法还原'})
        
        # 获取当前数据快照（用于还原日志记录）
        current_data = c.execute("SELECT * FROM gongwen WHERE id = ?", (target_id,)).fetchone()
        current_data = dict(current_data) if current_data else None
        
        fields = ['xuhao', 'file_time', 'laiwen_jiguan', 'wenhao', 'file_content',
                  'lingdao_pishi', 'pishi_date', 'zhuangtai', 'zeren_bumen',
                  'yici_yaozhang', 'erci_yaozhang', 'beizhu', 'attachment_name', 'attachment_path']
        set_clause = ', '.join([f"{f} = ?" for f in fields])
        values = [old_data.get(f, '') for f in fields]
        values.append(target_id)
        c.execute(f"UPDATE gongwen SET {set_clause} WHERE id = ?", values)
        conn.commit()
        
        # 记录还原操作（包含 target_log_id 和 old_data）
        detail_log = {
            'target_log_id': log_id,
            'old_data': current_data
        }
        log_operation('还原', target_id, f'公文 #{target_id}', detail_log, request.remote_addr)
        
        conn.close()
        return jsonify({'success': True, 'message': '已还原到历史版本'})
    
    elif op_type == '删除':
        old_data = detail.get('old_data')
        if not old_data:
            conn.close()
            return jsonify({'error': '日志中无历史数据'})
        
        fields = ['xuhao', 'file_time', 'laiwen_jiguan', 'wenhao', 'file_content',
                  'lingdao_pishi', 'pishi_date', 'zhuangtai', 'zeren_bumen',
                  'yici_yaozhang', 'erci_yaozhang', 'beizhu', 'attachment_name', 'attachment_path']
        placeholders = ', '.join(['?'] * len(fields))
        values = [old_data.get(f, '') for f in fields]
        c.execute(f"INSERT INTO gongwen ({', '.join(fields)}) VALUES ({placeholders})", values)
        new_id = c.lastrowid
        conn.commit()
        
        # 记录还原操作
        detail_log = {
            'target_log_id': log_id,
            'old_data': None  # 删除还原没有旧数据可记录（因为记录是新插入的）
        }
        log_operation('还原', new_id, f'公文 #{new_id}', detail_log, request.remote_addr)
        
        conn.close()
        return jsonify({'success': True, 'message': f'已恢复公文，新ID: {new_id}'})
    
    conn.close()
    return jsonify({'error': '未知操作类型'})


@logs_bp.route('/api/undo/<int:log_id>')
def api_undo(log_id):
    """撤销一次还原操作"""
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    c = conn.cursor()
    
    log = c.execute("SELECT * FROM operation_log WHERE id = ?", (log_id,)).fetchone()
    if not log:
        conn.close()
        return jsonify({'error': '日志不存在'})
    
    if log['op_type'] != '还原':
        conn.close()
        return jsonify({'error': '只能撤销还原操作'})
    
    detail = log['op_detail']
    if detail:
        try:
            detail = json.loads(detail)
        except:
            detail = {}
    else:
        conn.close()
        return jsonify({'error': '日志中无历史数据'})
    
    old_data = detail.get('old_data')
    target_log_id = detail.get('target_log_id')
    if not old_data:
        conn.close()
        return jsonify({'error': '日志中无旧数据，无法撤销'})
    
    target_id = log['target_id']
    if not target_id:
        conn.close()
        return jsonify({'error': '无关联目标ID'})
    
    existing = c.execute("SELECT id FROM gongwen WHERE id = ?", (target_id,)).fetchone()
    if not existing:
        conn.close()
        return jsonify({'error': '目标记录已不存在，无法撤销'})
    
    # 获取当前数据快照（用于撤销日志记录）
    current_data = c.execute("SELECT * FROM gongwen WHERE id = ?", (target_id,)).fetchone()
    current_data = dict(current_data) if current_data else None
    
    fields = ['xuhao', 'file_time', 'laiwen_jiguan', 'wenhao', 'file_content',
              'lingdao_pishi', 'pishi_date', 'zhuangtai', 'zeren_bumen',
              'yici_yaozhang', 'erci_yaozhang', 'beizhu', 'attachment_name', 'attachment_path']
    set_clause = ', '.join([f"{f} = ?" for f in fields])
    values = [old_data.get(f, '') for f in fields]
    values.append(target_id)
    c.execute(f"UPDATE gongwen SET {set_clause} WHERE id = ?", values)
    conn.commit()
    
    # 记录撤销操作
    undo_detail = {
        'undo_log_id': log_id,
        'old_data': current_data
    }
    log_operation('撤销还原', target_id, f'公文 #{target_id}', undo_detail, request.remote_addr)
    
    conn.close()
    return jsonify({'success': True, 'message': '已撤销还原操作'})
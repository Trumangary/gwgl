# -*- coding: utf-8 -*-
import io
import re
from datetime import datetime
from openpyxl import Workbook, load_workbook
from openpyxl.styles import Font, Alignment
from utils.db import execute_update, get_connection, close


def convert_date(val):
    """将多种日期格式转换为 YYYY-MM-DD 格式"""
    if not val:
        return ''
    val = str(val).strip()
    if re.match(r'^\d{4}-\d{2}-\d{2}$', val):
        return val
    if re.match(r'^\d{4}/\d{2}/\d{2}$', val):
        return val.replace('/', '-')
    if re.match(r'^\d{4}-\d{1,2}-\d{1,2}$', val):
        parts = val.split('-')
        return f"{parts[0]}-{int(parts[1]):02d}-{int(parts[2]):02d}"
    match = re.match(r'^(\d{1,2})\.(\d{1,2})$', val)
    if match:
        month, day = int(match.group(1)), int(match.group(2))
        year = datetime.now().year
        now = datetime.now()
        if month > now.month:
            year = now.year - 1
        else:
            year = now.year
        return f'{year:04d}-{month:02d}-{day:02d}'
    match = re.match(r'^(\d{1,2})/(\d{1,2})$', val)
    if match:
        month, day = int(match.group(1)), int(match.group(2))
        year = datetime.now().year
        now = datetime.now()
        if month > now.month:
            year = now.year - 1
        else:
            year = now.year
        return f'{year:04d}-{month:02d}-{day:02d}'
    return val


def validate_excel_file(file, allowed_extensions=('.xlsx', '.xls')):
    if not file or file.filename == '':
        return False, '请选择文件'
    ext = file.filename.lower()
    if not ext.endswith(allowed_extensions):
        return False, f'请上传 Excel 文件（{", ".join(allowed_extensions)}）'
    try:
        wb = load_workbook(file.stream)
        ws = wb.active
        return True, ws
    except Exception as e:
        return False, f'读取文件失败：{e}'


def read_excel_headers(ws):
    headers = []
    for cell in ws[1]:
        if cell.value:
            headers.append(str(cell.value).strip())
        else:
            break
    return headers


def get_val_by_field(field, row_data, col_idx):
    idx = col_idx.get(field)
    if idx is None or len(row_data) < idx:
        return ''
    val = row_data[idx - 1]
    return str(val).strip() if val is not None else ''


def build_col_idx(headers, alias_mapping=None):
    col_idx = {h: i for i, h in enumerate(headers, start=1)}
    if alias_mapping:
        for alias, target in alias_mapping.items():
            if alias in col_idx and target not in col_idx:
                col_idx[target] = col_idx[alias]
    return col_idx


def validate_import_data(ws, col_idx, get_val_func, field_map, validation_rules, allowed_status):
    """
    校验导入数据
    validation_rules: 包含 required, at_least_one, date_fields, status_field
    """
    errors = []
    row_num = 2
    
    for row_data in ws.iter_rows(min_row=2, values_only=True):
        if all(cell is None or str(cell).strip() == '' for cell in row_data):
            row_num += 1
            continue
        
        row_errors = []
        row_values = {}
        
        # 获取所有字段值
        for field in field_map.values():
            row_values[field] = get_val_func(field, row_data)
        
        # 校验：至少填一个
        if 'at_least_one' in validation_rules:
            at_least_one_fields = validation_rules['at_least_one']
            if not any(row_values.get(f) for f in at_least_one_fields):
                row_errors.append(f'{"、".join(at_least_one_fields)}至少填一个')
        
        # 校验：必填字段
        if 'required' in validation_rules:
            for field in validation_rules['required']:
                if not row_values.get(field):
                    row_errors.append(f'{field}不能为空')
        
        # 校验：日期字段
        if 'date_fields' in validation_rules:
            for field in validation_rules['date_fields']:
                val = row_values.get(field)
                if val and not convert_date(val):
                    row_errors.append(f'{field}格式有误（支持格式：2026-05-03、2026/05/03、5.3、5/3）')
        
        # 校验：状态字段
        if 'status_field' in validation_rules:
            status_field = validation_rules['status_field']
            val = row_values.get(status_field)
            if val and allowed_status and val not in allowed_status:
                row_errors.append(f'{status_field}值无效（允许值：{", ".join(allowed_status)}）')
        
        if row_errors:
            errors.append({
                'row': row_num,
                'data': row_values,
                'errors': row_errors
            })
        
        row_num += 1
    
    return errors


def import_excel_data(ws, col_idx, field_map, table_name, get_val_func, 
                      allowed_status=None, status_field='状态', default_status='待签批'):
    """
    执行导入（校验通过后调用）
    """
    conn = get_connection()
    c = conn.cursor()
    success = 0
    
    for row_data in ws.iter_rows(min_row=2, values_only=True):
        if all(cell is None or str(cell).strip() == '' for cell in row_data):
            continue
        
        row_values = {}
        for field in field_map.values():
            row_values[field] = get_val_func(field, row_data)
        
        # 跳过关键字段都为空的行
        if not row_values.get('来文机关') and not row_values.get('文号'):
            continue
        
        # 处理状态
        status_val = row_values.get(status_field)
        if status_val and allowed_status and status_val in allowed_status:
            row_values[status_field] = status_val
        else:
            row_values[status_field] = default_status
        
        # 处理日期
        for field in ['文件时间', '签批日期']:
            if field in row_values and row_values[field]:
                row_values[field] = convert_date(row_values[field])
        
        # 构建插入数据（数据库字段名 -> 值）
        insert_data = {}
        for db_field, excel_field in field_map.items():
            if excel_field in row_values:
                insert_data[db_field] = row_values[excel_field]
        
        try:
            fields = ', '.join(insert_data.keys())
            placeholders = ', '.join(['?'] * len(insert_data))
            sql = f"INSERT INTO {table_name} ({fields}) VALUES ({placeholders})"
            c.execute(sql, list(insert_data.values()))
            success += 1
        except:
            pass
    
    conn.commit()
    close(conn)
    return success


def generate_export_file(table_name, field_mapping, headers, filename_prefix, fields_to_query=None):
    """
    生成导出 Excel 文件
    field_mapping: 数据库字段 → 显示名称
    """
    from utils.db import execute_query
    
    if fields_to_query:
        fields = ', '.join(fields_to_query)
    else:
        fields = '*'
    
    sql = f"SELECT {fields} FROM {table_name} ORDER BY id"
    rows = execute_query(sql, fetch_all=True) or []
    
    wb = Workbook()
    ws = wb.active
    ws.title = filename_prefix
    
    # 写入表头
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')
    
    # 写入数据
    for row in rows:
        row_dict = dict(row)
        row_data = []
        for db_field in (fields_to_query or row_dict.keys()):
            row_data.append(row_dict.get(db_field, ''))
        ws.append(row_data)
    
    # 调整列宽
    for col in ws.columns:
        max_len = 0
        for cell in col:
            if cell.value and len(str(cell.value)) > max_len:
                max_len = len(str(cell.value))
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 30)
    
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output


def generate_template(headers, sample_data=None, template_name='模板'):
    """
    生成导入模板
    """
    wb = Workbook()
    ws = wb.active
    ws.title = template_name
    
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.alignment = Alignment(horizontal='center')
    
    if sample_data:
        ws.append(sample_data)
    
    for col in ws.columns:
        max_len = 0
        for cell in col:
            if cell.value and len(str(cell.value)) > max_len:
                max_len = len(str(cell.value))
        ws.column_dimensions[col[0].column_letter].width = min(max_len + 2, 30)
    
    output = io.BytesIO()
    wb.save(output)
    output.seek(0)
    return output
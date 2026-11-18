# -*- coding: utf-8 -*-
from utils.db import execute_query, execute_update, get_connection, close
from utils.pagination import get_page_params, calc_total_pages, calc_page_range

def get_list(table_name, fields=None, conditions=None, params=None, 
             order_by='id DESC', page=1, per_page=20):
    where_clause = ''
    if conditions:
        where_clause = ' WHERE ' + ' AND '.join(conditions)
    count_sql = f"SELECT COUNT(*) FROM {table_name}{where_clause}"
    total_count = execute_query(count_sql, params, fetch_one=True)[0] or 0
    page, per_page, offset = get_page_params({'page': page, 'per_page': per_page})
    total_pages = calc_total_pages(total_count, per_page)
    if page > total_pages:
        page = total_pages
    fields_str = '*' if not fields else ', '.join(fields)
    data_sql = f"SELECT {fields_str} FROM {table_name}{where_clause} ORDER BY {order_by} LIMIT ? OFFSET ?"
    data_params = (params or []) + [per_page, offset]
    rows = execute_query(data_sql, data_params, fetch_all=True) or []
    return rows, total_count, page, per_page, total_pages

def get_by_id(table_name, id, fields=None):
    fields_str = '*' if not fields else ', '.join(fields)
    sql = f"SELECT {fields_str} FROM {table_name} WHERE id = ?"
    result = execute_query(sql, (id,), fetch_one=True)
    return dict(result) if result else None

def insert_record(table_name, data):
    try:
        fields = ', '.join(data.keys())
        placeholders = ', '.join(['?'] * len(data))
        sql = f"INSERT INTO {table_name} ({fields}) VALUES ({placeholders})"
        rowcount, lastrowid = execute_update(sql, list(data.values()))
        return True, lastrowid, None
    except Exception as e:
        return False, None, str(e)

def update_record(table_name, id, data):
    try:
        set_clause = ', '.join([f"{k} = ?" for k in data.keys()])
        sql = f"UPDATE {table_name} SET {set_clause} WHERE id = ?"
        params = list(data.values()) + [id]
        rowcount, _ = execute_update(sql, params)
        if rowcount == 0:
            return False, '记录不存在或已被其他用户删除，请刷新后重试'
        return True, None
    except Exception as e:
        return False, str(e)

def delete_record(table_name, id):
    try:
        sql = f"DELETE FROM {table_name} WHERE id = ?"
        rowcount, _ = execute_update(sql, (id,))
        if rowcount == 0:
            return False, '记录不存在或已被其他用户删除'
        return True, None
    except Exception as e:
        return False, str(e)
# -*- coding: utf-8 -*-
import sqlite3
from config import DB_PATH

def get_connection():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute('PRAGMA busy_timeout=10000')
    except Exception:
        pass
    return conn

def get_cursor(conn):
    return conn.cursor()

def close(conn):
    if conn:
        conn.close()

def execute_query(sql, params=None, fetch_one=False, fetch_all=False, row_factory=True):
    conn = get_connection()
    c = conn.cursor()
    try:
        if params:
            c.execute(sql, params)
        else:
            c.execute(sql)
        if fetch_one:
            result = c.fetchone()
            conn.close()
            return result
        if fetch_all:
            result = c.fetchall()
            conn.close()
            return result
        return c
    except Exception as e:
        conn.close()
        raise e

def execute_update(sql, params=None, commit=True):
    conn = get_connection()
    c = conn.cursor()
    try:
        if params:
            c.execute(sql, params)
        else:
            c.execute(sql)
        if commit:
            conn.commit()
        lastrowid = c.lastrowid
        rowcount = c.rowcount
        conn.close()
        return rowcount, lastrowid
    except Exception as e:
        conn.rollback()
        conn.close()
        raise e

def get_count(table_name, conditions=None, params=None):
    where_clause = ''
    if conditions:
        where_clause = ' WHERE ' + ' AND '.join(conditions)
    sql = f"SELECT COUNT(*) FROM {table_name}{where_clause}"
    result = execute_query(sql, params, fetch_one=True)
    return result[0] if result else 0

def table_exists(table_name):
    sql = "SELECT name FROM sqlite_master WHERE type='table' AND name=?"
    result = execute_query(sql, (table_name,), fetch_one=True)
    return result is not None

def get_db():
    return get_connection()

def get_db():
    """返回 sqlite3.Connection（row_factory = sqlite3.Row）"""
    return get_connection()

def insert_guarded(table_name, data, precheck=None):
    """带写锁的普通插入（不自动分配序号）。

    用于电子签批等无序号台账，保证「查重 → 插入」在同一个写锁事务内完成。
    返回： (success, new_id, error)
    """
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        if precheck:
            err = precheck(conn)
            if err:
                conn.rollback()
                return False, None, err
        c = conn.cursor()
        data = dict(data)
        fields = ', '.join(data.keys())
        placeholders = ', '.join(['?'] * len(data))
        c.execute(f"INSERT INTO {table_name} ({fields}) VALUES ({placeholders})",
                  list(data.values()))
        new_id = c.lastrowid
        conn.commit()
        return True, new_id, None
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False, None, str(e)
    finally:
        if conn:
            conn.close()

def insert_with_next_xuhao(table_name, data, scope_where='', precheck=None):
    """并发安全的自动序号插入。

    在 BEGIN IMMEDIATE 事务内计算 MAX(xuhao)+1 并插入，
    保证多用户同时新增时序号不重复。
    参数：
      table_name  目标表
      data        字段字典（不应包含 xuhao 键，序号由本函数分配）
      scope_where 计算 MAX 的附加条件，如 "sign_type='paper'"
      precheck    可选回调 precheck(conn) -> 错误消息或 None；
                  在取得写锁后执行，用于文号查重等锁内校验
    返回： (success, new_id, error)
    """
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH, timeout=10)
        conn.row_factory = sqlite3.Row
        conn.execute('BEGIN IMMEDIATE')
        if precheck:
            err = precheck(conn)
            if err:
                conn.rollback()
                return False, None, err
        c = conn.cursor()
        sql_max = f"SELECT MAX(xuhao) FROM {table_name}"
        if scope_where:
            sql_max += f" WHERE {scope_where}"
        row = c.execute(sql_max).fetchone()
        mx = row[0] if row else None
        data = dict(data)
        data['xuhao'] = (int(mx) + 1) if mx is not None else 1
        fields = ', '.join(data.keys())
        placeholders = ', '.join(['?'] * len(data))
        c.execute(f"INSERT INTO {table_name} ({fields}) VALUES ({placeholders})",
                  list(data.values()))
        new_id = c.lastrowid
        conn.commit()
        return True, new_id, None
    except Exception as e:
        if conn:
            try:
                conn.rollback()
            except Exception:
                pass
        return False, None, str(e)
    finally:
        if conn:
            conn.close()
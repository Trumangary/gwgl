# -*- coding: utf-8 -*-
import math

def get_page_params(request_args):
    page = request_args.get('page', 1, type=int)
    per_page = request_args.get('per_page', 20, type=int)
    if page < 1:
        page = 1
    if per_page < 1:
        per_page = 20
    offset = (page - 1) * per_page
    return page, per_page, offset

def calc_total_pages(total_count, per_page):
    return math.ceil(total_count / per_page) if total_count > 0 else 1

def calc_page_range(page, total_pages):
    if total_pages <= 10:
        return list(range(1, total_pages + 1))
    if page <= 6:
        return list(range(1, 11))
    elif page >= total_pages - 5:
        return list(range(total_pages - 9, total_pages + 1))
    else:
        return list(range(page - 4, page + 6))
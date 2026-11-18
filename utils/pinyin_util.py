# -*- coding: utf-8 -*-
from pypinyin import pinyin, Style

def get_pinyin_initials(text):
    if not text:
        return ''
    result = ''
    for char in text:
        try:
            p = pinyin(char, style=Style.FIRST_LETTER, errors='ignore')
            if p and p[0]:
                result += p[0][0].upper()
            else:
                result += char
        except:
            result += char
    return result

def get_full_pinyin(text):
    if not text:
        return ''
    try:
        p = pinyin(text, style=Style.NORMAL, errors='ignore')
        return ''.join([item[0] for item in p if item])
    except:
        return text

def build_pinyin_maps(items):
    pinyin_map = {}
    full_pinyin_map = {}
    for item in items:
        pinyin_map[item] = get_pinyin_initials(item)
        full_pinyin_map[item] = get_full_pinyin(item)
    return pinyin_map, full_pinyin_map
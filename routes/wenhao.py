# -*- coding: utf-8 -*-
from flask import Blueprint, request, jsonify
from utils.wenhao_check import find_duplicates, build_tip, SCOPE_RULES

wenhao_bp = Blueprint('wenhao', __name__, url_prefix='/api')


@wenhao_bp.route('/check_duplicate', methods=['POST'])
def api_check_duplicate():
    data = request.get_json(silent=True) or request.form
    wenhao = data.get('wenhao', '')
    scope = data.get('scope', '')
    exclude_id = data.get('exclude_id') or None
    from_ledger = data.get('from_ledger') or None
    from_id = data.get('from_id') or None

    if scope not in SCOPE_RULES:
        return jsonify({'ok': False, 'msg': '无效的台账类型'}), 400

    exclude = (from_ledger, from_id) if from_ledger and from_id else None
    hits = find_duplicates(wenhao, scope, exclude_id=exclude_id, exclude=exclude)
    return jsonify({
        'ok': True,
        'duplicate': bool(hits),
        'hits': hits,
        'tip': build_tip(hits),
    })
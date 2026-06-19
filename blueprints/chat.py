from datetime import datetime
from flask import Blueprint, request, jsonify
from shared import (get_db, get_user, login_required, rate_limit,
    _online, _typing, update_online, get_pagination_args)

chat_bp = Blueprint('chat', __name__)

# ─── Messages ────────────────────────────────────────────────────────

@chat_bp.route('/api/messages')
def api_messages():
    page, per_page, offset = get_pagination_args()
    tid = request.args.get('tournament_id', type=int)
    receiver = request.args.get('receiver_id', type=int)
    db = get_db()
    if receiver:
        user = get_user()
        if not user: return jsonify({'error': 'Unauthorized'}), 401
        total = db.execute('''SELECT COUNT(*) as c FROM messages
            WHERE ((user_id=? AND receiver_id=?) OR (user_id=? AND receiver_id=?))
            AND tournament_id IS NULL''', (user['id'], receiver, receiver, user['id'])).fetchone()['c']
        rows = db.execute('''SELECT m.*, u.username FROM messages m
            JOIN users u ON u.id = m.user_id
            WHERE ((m.user_id=? AND m.receiver_id=?) OR (m.user_id=? AND m.receiver_id=?))
            AND m.tournament_id IS NULL
            ORDER BY m.created DESC LIMIT ? OFFSET ?''', (user['id'], receiver, receiver, user['id'], per_page, offset)).fetchall()
    elif tid:
        total = db.execute("SELECT COUNT(*) as c FROM messages WHERE tournament_id=? AND receiver_id IS NULL", (tid,)).fetchone()['c']
        rows = db.execute('''SELECT m.*, u.username FROM messages m
            JOIN users u ON u.id = m.user_id
            WHERE m.tournament_id=? AND m.receiver_id IS NULL ORDER BY m.created DESC LIMIT ? OFFSET ?''', (tid, per_page, offset)).fetchall()
    else:
        total = db.execute("SELECT COUNT(*) as c FROM messages WHERE tournament_id IS NULL AND receiver_id IS NULL").fetchone()['c']
        rows = db.execute('''SELECT m.*, u.username FROM messages m
            JOIN users u ON u.id = m.user_id
            WHERE m.tournament_id IS NULL AND m.receiver_id IS NULL ORDER BY m.created DESC LIMIT ? OFFSET ?''', (per_page, offset)).fetchall()
    return jsonify({'data': [dict(r) for r in reversed(rows)], 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

@chat_bp.route('/api/messages', methods=['POST'])
@login_required
@rate_limit(20, 60)
def api_send_message():
    data = request.json
    content = data.get('content', '').strip()
    if not content: return jsonify({'error': 'Empty message'}), 400
    user = get_user()
    db = get_db()
    receiver_id = data.get('receiver_id')
    db.execute("INSERT INTO messages (tournament_id, user_id, receiver_id, content) VALUES (?,?,?,?)",
        (data.get('tournament_id'), user['id'], receiver_id, content))
    if receiver_id and not data.get('tournament_id'):
        db.execute("INSERT INTO notifications (user_id, from_user_id, type, message, link) VALUES (?,?,?,?,?)",
            (receiver_id, user['id'], 'dm', f'رسالة من {user["username"]}', f'/chat/{receiver_id}'))
    db.commit()
    return jsonify({'ok': True}), 201

@chat_bp.route('/api/messages/<int:mid>', methods=['DELETE'])
@login_required
def api_delete_message(mid):
    user = get_user()
    db = get_db()
    m = db.execute("SELECT * FROM messages WHERE id=?", (mid,)).fetchone()
    if not m: return jsonify({'error': 'Not found'}), 404
    if user['id'] != m['user_id'] and user['role'] != 'admin':
        if not (m['tournament_id'] and db.execute("SELECT 1 FROM tournaments WHERE id=? AND owner_id=?", (m['tournament_id'], user['id'])).fetchone()):
            return jsonify({'error': 'Forbidden'}), 403
    db.execute("DELETE FROM messages WHERE id=?", (mid,))
    db.commit()
    return jsonify({'ok': True})

# ─── Conversations ───────────────────────────────────────────────────

@chat_bp.route('/api/chat/conversations')
@login_required
def api_chat_conversations():
    user = get_user()
    db = get_db()
    t_rows = db.execute('''SELECT DISTINCT t.id, t.title, t.status,
        (SELECT MAX(created) FROM messages WHERE tournament_id=t.id AND receiver_id IS NULL) as last_msg
        FROM tournaments t
        JOIN participants p ON p.tournament_id = t.id
        JOIN members m ON m.participant_id = p.id
        WHERE m.user_id=?
        ORDER BY last_msg DESC''', (user['id'],)).fetchall()
    conversations = []
    for t in t_rows:
        conversations.append({'type': 'tournament', 'id': t['id'], 'title': t['title'], 'status': t['status'], 'last_msg': t['last_msg']})
    dm_rows = db.execute('''SELECT DISTINCT
        CASE WHEN m.user_id=? THEN m.receiver_id ELSE m.user_id END as partner_id
        FROM messages m WHERE (m.user_id=? OR m.receiver_id=?) AND m.receiver_id IS NOT NULL
        AND m.tournament_id IS NULL''', (user['id'], user['id'], user['id'])).fetchall()
    for r in dm_rows:
        partner = db.execute("SELECT id, username FROM users WHERE id=?", (r['partner_id'],)).fetchone()
        if partner:
            last = db.execute('''SELECT MAX(created) as last_msg FROM messages
                WHERE ((user_id=? AND receiver_id=?) OR (user_id=? AND receiver_id=?))
                AND tournament_id IS NULL''', (user['id'], partner['id'], partner['id'], user['id'])).fetchone()
            conversations.append({'type': 'dm', 'id': partner['id'], 'title': partner['username'], 'partner_id': partner['id'], 'last_msg': last['last_msg'] if last else None})
    conversations.sort(key=lambda c: c.get('last_msg') or '', reverse=True)
    return jsonify({'data': conversations})

# ─── Typing Indicator ────────────────────────────────────────────────

@chat_bp.route('/api/chat/typing', methods=['POST'])
@login_required
def api_typing():
    user = get_user()
    data = request.json
    conv_key = data.get('conv_key', '')
    if not conv_key: return jsonify({'error': 'conv_key required'}), 400
    _typing[(conv_key, user['id'])] = datetime.now().timestamp()
    return jsonify({'ok': True})

@chat_bp.route('/api/chat/typing')
def api_get_typing():
    conv_key = request.args.get('conv_key', '')
    if not conv_key: return jsonify({'error': 'conv_key required'}), 400
    result = {}
    for (ck, uid), ts in list(_typing.items()):
        if ck == conv_key and ts > datetime.now().timestamp() - 5:
            result[str(uid)] = True
    return jsonify({'data': result})

# ─── Online Status ───────────────────────────────────────────────────

@chat_bp.route('/api/users/online', methods=['POST'])
@login_required
def api_ping_online():
    user = get_user()
    update_online(user['id'])
    return jsonify({'ok': True})

@chat_bp.route('/api/users/online')
def api_get_online():
    cutoff = datetime.now().timestamp() - 30
    for uid in list(_online.keys()):
        if _online[uid] < cutoff: del _online[uid]
    return jsonify({'data': list(_online.keys())})

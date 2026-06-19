from datetime import datetime, timedelta
import math
from flask import Blueprint, request, jsonify
from shared import (get_db, get_user, login_required, rate_limit,
    fmt_tournament, fmt_participant, log_activity, _is_owner_or_admin,
    _generate_round_robin, _propagate_winner, combine_dt, next_pow2,
    get_pagination_args, compute_user_badges, _generate_tournament_code)

tournaments_bp = Blueprint('tournaments', __name__)

# ─── Tournaments CRUD ────────────────────────────────────────────────

@tournaments_bp.route('/api/tournaments')
def api_tournaments():
    page, per_page, offset = get_pagination_args()
    db = get_db()
    total = db.execute("SELECT COUNT(*) as c FROM tournaments").fetchone()['c']
    rows = db.execute("SELECT * FROM tournaments ORDER BY created DESC LIMIT ? OFFSET ?", (per_page, offset)).fetchall()
    return jsonify({'data': [fmt_tournament(r) for r in rows], 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

@tournaments_bp.route('/api/tournaments', methods=['POST'])
@login_required
def api_create_tournament():
    data = request.json
    title, game = data.get('title', '').strip(), data.get('game', '').strip()
    if not title or not game:
        return jsonify({'error': 'Title and game are required'}), 400
    user = get_user()
    db = get_db()
    code = _generate_tournament_code(db)
    if not code:
        return jsonify({'error': 'Failed to generate unique code'}), 500
    cur = db.execute('''INSERT INTO tournaments 
        (title, game, description, format, team_size, max_teams, prize,
         start_date, start_time, end_date, end_time, register_before, owner_id, code)
        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
        (title, game, data.get('description', ''), data.get('format', 'single'),
         int(data.get('team_size', 1)), int(data.get('max_teams', 16)),
         data.get('prize', '0 $'),
         data.get('start_date'), data.get('start_time'),
         data.get('end_date'), data.get('end_time'),
         data.get('register_before'), user['id'], code))
    db.commit()
    log_activity(db, user['id'], 'created', 'tournament', cur.lastrowid, title)
    return jsonify({'id': cur.lastrowid, 'code': code}), 201

@tournaments_bp.route('/api/tournaments/<int:id>')
def api_tournament(id):
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (id,)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    return jsonify({'data': fmt_tournament(t)})

@tournaments_bp.route('/api/tournaments/by-code/<code>')
def api_tournament_by_code(code):
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE code=?", (code.upper(),)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    return jsonify({'data': fmt_tournament(t)})

@tournaments_bp.route('/api/tournaments/<int:id>', methods=['PUT'])
@login_required
def api_update_tournament(id):
    data = request.json
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (id,)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    user = get_user()
    if t['owner_id'] != user['id'] and user['role'] != 'admin':
        return jsonify({'error': 'Forbidden'}), 403
    fields = ['title', 'game', 'description', 'format', 'status', 'team_size', 'max_teams', 'prize', 'start_date', 'start_time', 'end_date', 'end_time', 'register_before']
    updates = {k: data.get(k) for k in fields if k in data}
    if updates:
        sets = ', '.join(f"{k}=?" for k in updates)
        vals = list(updates.values()) + [id]
        db.execute(f"UPDATE tournaments SET {sets} WHERE id=?", vals)
        db.commit()
    return jsonify({'ok': True})

@tournaments_bp.route('/api/games')
def api_games():
    db = get_db()
    rows = db.execute("SELECT DISTINCT game FROM tournaments WHERE game IS NOT NULL AND game != '' ORDER BY game").fetchall()
    return jsonify({'data': [r['game'] for r in rows]})

# ─── Participants / Join ─────────────────────────────────────────────

@tournaments_bp.route('/api/tournaments/<int:tid>/participants')
def api_participants(tid):
    db = get_db()
    rows = db.execute("SELECT * FROM participants WHERE tournament_id=? ORDER BY seed, created", (tid,)).fetchall()
    return jsonify({'data': [fmt_participant(r) for r in rows]})

@tournaments_bp.route('/api/tournaments/<int:tid>/join', methods=['POST'])
@login_required
def api_join(tid):
    data = request.json or {}
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    if t['status'] != 'open': return jsonify({'error': 'Tournament is not open'}), 400
    user = get_user()
    if db.execute("SELECT 1 FROM tournament_bans WHERE tournament_id=? AND user_id=?", (tid, user['id'])).fetchone():
        return jsonify({'error': 'You are banned from this tournament'}), 403
    has_qs = db.execute("SELECT 1 FROM tournament_questions WHERE tournament_id=? LIMIT 1", (tid,)).fetchone()
    answers = data.get('answers')
    if has_qs:
        if not answers:
            return jsonify({'error': 'هذه البطولة تتطلب إجابة على الأسئلة أولاً', 'requires_questions': True}), 400
        existing_app = db.execute("SELECT id FROM tournament_applications WHERE tournament_id=? AND user_id=? AND status='pending'", (tid, user['id'])).fetchone()
        if existing_app:
            return jsonify({'error': 'لديك طلب انضمام قيد المراجعة بالفعل'}), 400
        cur = db.execute("INSERT INTO tournament_applications (tournament_id, user_id) VALUES (?,?)", (tid, user['id']))
        app_id = cur.lastrowid
        for ans in answers:
            qid = ans.get('question_id')
            text = ans.get('answer', '').strip()
            if qid and text:
                db.execute("INSERT INTO tournament_answers (tournament_id, user_id, question_id, answer, application_id) VALUES (?,?,?,?,?)",
                    (tid, user['id'], qid, text, app_id))
        db.commit()
        log_activity(db, user['id'], 'applied', 'tournament', tid, t['title'])
        owner = db.execute("SELECT id FROM users WHERE id=?", (t['owner_id'],)).fetchone()
        if owner:
            db.execute("INSERT INTO notifications (user_id, from_user_id, type, message, link) VALUES (?,?,?,?,?)",
                (owner['id'], user['id'], 'application', f'طلب انضمام جديد من {user["username"]}', f'/tournaments/{tid}'))
        db.commit()
        return jsonify({'ok': True, 'applied': True, 'application_id': app_id}), 201
    count = db.execute("SELECT COUNT(*) as c FROM participants WHERE tournament_id=?", (tid,)).fetchone()['c']
    if count >= t['max_teams']: return jsonify({'error': 'Tournament is full'}), 400
    existing = db.execute('''SELECT p.id FROM participants p
        JOIN members m ON m.participant_id = p.id
        WHERE p.tournament_id=? AND m.user_id=?''', (tid, user['id'])).fetchone()
    if existing: return jsonify({'error': 'Already joined'}), 400
    if answers:
        for ans in answers:
            qid = ans.get('question_id')
            text = ans.get('answer', '').strip()
            if qid and text:
                db.execute("INSERT INTO tournament_answers (tournament_id, user_id, question_id, answer) VALUES (?,?,?,?)",
                    (tid, user['id'], qid, text))
    cur = db.execute("INSERT INTO participants (tournament_id, name, owner_id) VALUES (?,?,?)",
        (tid, user['username'], user['id']))
    pid = cur.lastrowid
    db.execute("INSERT INTO members (participant_id, user_id) VALUES (?,?)", (pid, user['id']))
    db.commit()
    log_activity(get_db(), user['id'], 'joined', 'tournament', tid, t['title'])
    return jsonify({'ok': True})

# ─── Kick ────────────────────────────────────────────────────────────

@tournaments_bp.route('/api/tournaments/<int:tid>/kick/<int:uid>', methods=['POST'])
@login_required
def api_kick_participant(tid, uid):
    user = get_user()
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    if t['owner_id'] != user['id'] and user['role'] != 'admin':
        return jsonify({'error': 'Forbidden'}), 403
    p = db.execute('''SELECT p.id FROM participants p
        JOIN members m ON m.participant_id = p.id
        WHERE p.tournament_id=? AND m.user_id=?''', (tid, uid)).fetchone()
    if not p: return jsonify({'error': 'Not in tournament'}), 400
    db.execute("DELETE FROM members WHERE participant_id=? AND user_id=?", (p['id'], uid))
    db.execute("DELETE FROM participants WHERE id=? AND (SELECT COUNT(*) FROM members WHERE participant_id=?) = 0", (p['id'], p['id']))
    db.commit()
    log_activity(db, user['id'], 'kicked', 'tournament', tid, f"kicked user #{uid}")
    return jsonify({'ok': True})

# ─── Bracket / Matches ───────────────────────────────────────────────

@tournaments_bp.route('/api/tournaments/<int:tid>/matches')
def api_matches(tid):
    db = get_db()
    rows = db.execute('''SELECT m.*, t1.name as team1_name, t2.name as team2_name, w.name as winner_name
        FROM matches m
        LEFT JOIN participants t1 ON t1.id = m.team1_id
        LEFT JOIN participants t2 ON t2.id = m.team2_id
        LEFT JOIN participants w ON w.id = m.winner_id
        WHERE m.tournament_id=? ORDER BY m.round, m.pos''', (tid,)).fetchall()
    return jsonify({'data': [dict(r) for r in rows]})

@tournaments_bp.route('/api/tournaments/<int:tid>/generate', methods=['POST'])
@login_required
def api_generate_bracket(tid):
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    user = get_user()
    if t['owner_id'] != user['id'] and user['role'] != 'admin':
        return jsonify({'error': 'Forbidden'}), 403
    existing = db.execute("SELECT id FROM matches WHERE tournament_id=?", (tid,)).fetchone()
    if existing: return jsonify({'error': 'Bracket already generated'}), 400
    parts = db.execute("SELECT * FROM participants WHERE tournament_id=? ORDER BY RANDOM()", (tid,)).fetchall()
    n = len(parts)
    if n < 2: return jsonify({'error': 'Need at least 2 participants'}), 400
    now = datetime.now()
    start_dt = combine_dt(t['start_date'], t['start_time']) or now
    end_dt = combine_dt(t['end_date'], t['end_time'])
    if t['format'] == 'round_robin':
        _generate_round_robin(db, tid, parts, start_dt, end_dt)
        db.execute("UPDATE tournaments SET status='running' WHERE id=?", (tid,))
        db.commit()
        return jsonify({'ok': True, 'message': 'Round-robin generated'})
    total = next_pow2(n)
    seeded = [None] * total
    idx = 0
    for p in parts:
        while idx < total and seeded[idx] is not None: idx += 1
        if idx >= total: break
        seeded[idx] = p['id']
        db.execute("UPDATE participants SET seed=? WHERE id=?", (idx+1, p['id']))
    rounds = int(math.log2(total))
    total_matches = total - 1
    if end_dt and end_dt > start_dt:
        gap = (end_dt - start_dt).total_seconds() / max(total_matches, 1)
    else:
        gap = 1800
    match_num = 0
    for r in range(1, rounds + 1):
        for p in range(total // (2 ** r)):
            scheduled = start_dt + timedelta(seconds=int(match_num * gap))
            db.execute('''INSERT INTO matches (tournament_id, round, pos, team1_id, team2_id, status, scheduled)
                VALUES (?,?,?,?,?,'waiting',?)''', (tid, r, p, None, None, scheduled.isoformat()))
            match_num += 1
    first_round = db.execute("SELECT id, round, pos FROM matches WHERE tournament_id=? AND round=1 ORDER BY pos", (tid,)).fetchall()
    for i, m in enumerate(first_round):
        t1 = seeded[i*2] if i*2 < total else None
        t2 = seeded[i*2+1] if i*2+1 < total else None
        if t1 or t2:
            status = 'ready'; winner = None
            if t1 and not t2: status = 'done'; winner = t1
            elif t2 and not t1: status = 'done'; winner = t2
            db.execute("UPDATE matches SET team1_id=?, team2_id=?, status=?, winner_id=? WHERE id=?", (t1, t2, status, winner, m['id']))
            if winner:
                _propagate_winner(db, tid, m['round'], m['pos'], winner)
    db.execute("UPDATE tournaments SET status='running' WHERE id=?", (tid,))
    db.commit()
    log_activity(get_db(), user['id'], 'started', 'tournament', tid, t['title'])
    return jsonify({'ok': True, 'message': 'Bracket generated'})

@tournaments_bp.route('/api/tournaments/<int:tid>/matches/<int:mid>', methods=['PUT'])
@login_required
def api_update_match(tid, mid):
    data = request.json
    db = get_db()
    m = db.execute("SELECT * FROM matches WHERE id=? AND tournament_id=?", (mid, tid)).fetchone()
    if not m: return jsonify({'error': 'Not found'}), 404
    user = get_user()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if t['owner_id'] != user['id'] and user['role'] != 'admin':
        return jsonify({'error': 'Forbidden'}), 403
    score1 = data.get('score1')
    score2 = data.get('score2')
    status = data.get('status', m['status'])
    winner = None
    if score1 is not None and score2 is not None:
        if score1 == score2: return jsonify({'error': 'Scores cannot be equal'}), 400
        winner = m['team1_id'] if score1 > score2 else m['team2_id']
        status = 'done'
    if status == 'bye' and m['team1_id'] and not m['team2_id']:
        winner = m['team1_id']; status = 'done'
    elif status == 'bye' and m['team2_id'] and not m['team1_id']:
        winner = m['team2_id']; status = 'done'
    db.execute("UPDATE matches SET score1=?, score2=?, winner_id=?, status=?, played=? WHERE id=?",
        (score1, score2, winner, status, datetime.now().isoformat() if status == 'done' else None, mid))
    if winner:
        _propagate_winner(db, tid, m['round'], m['pos'], winner)
    db.commit()
    user_data = get_user()
    log_activity(db, user_data['id'], 'scored', 'match', mid, f"Match #{mid} in tournament #{tid}")
    all_matches = db.execute("SELECT status FROM matches WHERE tournament_id=?", (tid,)).fetchall()
    if all(m['status'] == 'done' for m in all_matches):
        db.execute("UPDATE tournaments SET status='finished' WHERE id=?", (tid,))
        t_data = db.execute("SELECT title FROM tournaments WHERE id=?", (tid,)).fetchone()
        log_activity(db, user_data['id'], 'finished', 'tournament', tid, t_data['title'] if t_data else '')
        db.commit()
    return jsonify({'ok': True})

@tournaments_bp.route('/api/tournaments/<int:tid>/clear', methods=['POST'])
@login_required
def api_clear_bracket(tid):
    db = get_db()
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if not t: return jsonify({'error': 'Not found'}), 404
    user = get_user()
    if t['owner_id'] != user['id'] and user['role'] != 'admin':
        return jsonify({'error': 'Forbidden'}), 403
    db.execute("DELETE FROM matches WHERE tournament_id=?", (tid,))
    db.execute("UPDATE tournaments SET status='open' WHERE id=?", (tid,))
    db.commit()
    return jsonify({'ok': True})

# ─── Questions / Applications / Bans ─────────────────────────────────

@tournaments_bp.route('/api/tournaments/<int:tid>/questions', methods=['GET'])
def api_tournament_questions_get(tid):
    db = get_db()
    rows = db.execute("SELECT * FROM tournament_questions WHERE tournament_id=? ORDER BY id", (tid,)).fetchall()
    return jsonify({'data': [dict(r) for r in rows]})

@tournaments_bp.route('/api/tournaments/<int:tid>/questions', methods=['POST'])
@login_required
def api_add_question(tid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    question = request.json.get('question', '').strip()
    if not question: return jsonify({'error': 'Question is required'}), 400
    db = get_db()
    cur = db.execute("INSERT INTO tournament_questions (tournament_id, question) VALUES (?,?)", (tid, question))
    db.commit()
    log_activity(db, user['id'], 'added_question', 'tournament', tid, question)
    return jsonify({'id': cur.lastrowid}), 201

@tournaments_bp.route('/api/tournaments/<int:tid>/questions/<int:qid>', methods=['DELETE'])
@login_required
def api_delete_question(tid, qid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    db.execute("DELETE FROM tournament_questions WHERE id=? AND tournament_id=?", (qid, tid))
    db.commit()
    return jsonify({'ok': True})

@tournaments_bp.route('/api/tournaments/<int:tid>/applications')
@login_required
def api_applications(tid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    apps = db.execute('''SELECT ap.*, u.username FROM tournament_applications ap
        JOIN users u ON u.id = ap.user_id
        WHERE ap.tournament_id=? ORDER BY ap.created DESC''', (tid,)).fetchall()
    result = []
    for ap in apps:
        u = {'application_id': ap['id'], 'user_id': ap['user_id'], 'username': ap['username'], 'status': ap['status'], 'created': ap['created'], 'answers': []}
        ans = db.execute('''SELECT ta.*, tq.question FROM tournament_answers ta
            JOIN tournament_questions tq ON tq.id = ta.question_id
            WHERE ta.application_id=?''', (ap['id'],)).fetchall()
        for a in ans:
            u['answers'].append({'question': a['question'], 'answer': a['answer']})
        result.append(u)
    return jsonify({'data': result})

@tournaments_bp.route('/api/tournaments/<int:tid>/applications/<int:uid>/accept', methods=['POST'])
@login_required
def api_accept_application(tid, uid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    ap = db.execute("SELECT * FROM tournament_applications WHERE tournament_id=? AND user_id=? AND status='pending'", (tid, uid)).fetchone()
    if not ap: return jsonify({'error': 'No pending application found'}), 404
    t = db.execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    if t['status'] != 'open': return jsonify({'error': 'Tournament is not open'}), 400
    count = db.execute("SELECT COUNT(*) as c FROM participants WHERE tournament_id=?", (tid,)).fetchone()['c']
    if count >= t['max_teams']: return jsonify({'error': 'Tournament is full'}), 400
    applicant = db.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    if not applicant: return jsonify({'error': 'User not found'}), 404
    cur = db.execute("INSERT INTO participants (tournament_id, name, owner_id) VALUES (?,?,?)", (tid, applicant['username'], uid))
    pid = cur.lastrowid
    db.execute("INSERT INTO members (participant_id, user_id) VALUES (?,?)", (pid, uid))
    db.execute("UPDATE tournament_applications SET status='accepted' WHERE id=?", (ap['id'],))
    db.commit()
    log_activity(db, user['id'], 'accepted', 'tournament', tid, f"accepted user #{uid}")
    db.execute("INSERT INTO notifications (user_id, from_user_id, type, message, link) VALUES (?,?,?,?,?)",
        (uid, user['id'], 'application_accepted', f'تم قبول طلب انضمامك إلى {t["title"]}', f'/tournaments/{tid}'))
    db.commit()
    return jsonify({'ok': True, 'accepted': True})

@tournaments_bp.route('/api/tournaments/<int:tid>/applications/<int:uid>/reject', methods=['POST'])
@login_required
def api_reject_application(tid, uid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    ap = db.execute("SELECT * FROM tournament_applications WHERE tournament_id=? AND user_id=? AND status='pending'", (tid, uid)).fetchone()
    if not ap: return jsonify({'error': 'No pending application found'}), 404
    db.execute("UPDATE tournament_applications SET status='rejected' WHERE id=?", (ap['id'],))
    db.commit()
    log_activity(db, user['id'], 'rejected', 'tournament', tid, f"rejected user #{uid}")
    t = db.execute("SELECT title FROM tournaments WHERE id=?", (tid,)).fetchone()
    db.execute("INSERT INTO notifications (user_id, from_user_id, type, message, link) VALUES (?,?,?,?,?)",
        (uid, user['id'], 'application_rejected', f'تم رفض طلب انضمامك إلى {t["title"]}', f'/tournaments/{tid}'))
    db.commit()
    return jsonify({'ok': True, 'rejected': True})

@tournaments_bp.route('/api/tournaments/<int:tid>/ban/<int:uid>', methods=['POST'])
@login_required
def api_ban_user(tid, uid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    if uid == user['id']: return jsonify({'error': 'Cannot ban yourself'}), 400
    db = get_db()
    if db.execute("SELECT 1 FROM tournament_bans WHERE tournament_id=? AND user_id=?", (tid, uid)).fetchone():
        return jsonify({'error': 'Already banned'}), 400
    reason = request.json.get('reason', '') if request.json else ''
    db.execute("INSERT INTO tournament_bans (tournament_id, user_id, banned_by, reason) VALUES (?,?,?,?)", (tid, uid, user['id'], reason))
    db.commit()
    log_activity(db, user['id'], 'banned', 'tournament', tid, f"banned user #{uid}")
    return jsonify({'ok': True})

@tournaments_bp.route('/api/tournaments/<int:tid>/unban/<int:uid>', methods=['POST'])
@login_required
def api_unban_user(tid, uid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    db.execute("DELETE FROM tournament_bans WHERE tournament_id=? AND user_id=?", (tid, uid))
    db.commit()
    log_activity(db, user['id'], 'unbanned', 'tournament', tid, f"unbanned user #{uid}")
    return jsonify({'ok': True})

@tournaments_bp.route('/api/tournaments/<int:tid>/bans')
@login_required
def api_bans(tid):
    user = get_user()
    if not _is_owner_or_admin(tid, user):
        return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    rows = db.execute('''SELECT b.*, u.username FROM tournament_bans b
        JOIN users u ON u.id = b.user_id
        WHERE b.tournament_id=? ORDER BY b.created DESC''', (tid,)).fetchall()
    return jsonify({'data': [dict(r) for r in rows]})

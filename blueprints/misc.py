from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify
from shared import (get_db, get_user, login_required, rate_limit,
    fmt_tournament, fmt_user, log_activity, get_pagination_args,
    seed_badges, compute_user_badges)

misc_bp = Blueprint('misc', __name__)

# ─── Leaderboard ─────────────────────────────────────────────────────

@misc_bp.route('/api/leaderboard')
def api_leaderboard():
    page, per_page, offset = get_pagination_args()
    db = get_db()
    total = db.execute('''SELECT COUNT(*) as c FROM (SELECT p.id FROM participants p
        JOIN matches m ON m.winner_id = p.id GROUP BY p.id)''').fetchone()['c']
    rows = db.execute('''SELECT p.id as pid, p.name, p.tournament_id, COUNT(m.id) as wins
        FROM participants p JOIN matches m ON m.winner_id = p.id
        GROUP BY p.id ORDER BY wins DESC LIMIT ? OFFSET ?''', (per_page, offset)).fetchall()
    result = []
    for r in rows:
        t = db.execute("SELECT title FROM tournaments WHERE id=?", (r['tournament_id'],)).fetchone()
        result.append({'rank': offset + len(result) + 1, 'name': r['name'], 'wins': r['wins'], 'tournament': t['title'] if t else ''})
    return jsonify({'data': result, 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

# ─── Search ──────────────────────────────────────────────────────────

@misc_bp.route('/api/search')
@rate_limit(30, 60)
def api_search():
    page, per_page, offset = get_pagination_args()
    q = request.args.get('q', '').strip()
    status = request.args.get('status', '').strip()
    game = request.args.get('game', '').strip()
    db = get_db()
    sql = "SELECT * FROM tournaments WHERE 1=1"
    count_sql = "SELECT COUNT(*) as c FROM tournaments WHERE 1=1"
    params = []
    if q:
        sql += " AND (title LIKE ? OR game LIKE ? OR code LIKE ?)"
        count_sql += " AND (title LIKE ? OR game LIKE ? OR code LIKE ?)"
        params.extend([f'%{q}%', f'%{q}%', f'%{q.upper()}%'])
    if status and status in ('open','running','finished'):
        sql += " AND status=?"
        count_sql += " AND status=?"
        params.append(status)
    if game:
        sql += " AND game LIKE ?"
        count_sql += " AND game LIKE ?"
        params.append(f'%{game}%')
    total = db.execute(count_sql, params).fetchone()['c']
    sql += " ORDER BY created DESC LIMIT ? OFFSET ?"
    rows = db.execute(sql, params + [per_page, offset]).fetchall()
    return jsonify({'data': [fmt_tournament(r) for r in rows], 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

# ─── Dashboard ──────────────────────────────────────────────────────

@misc_bp.route('/api/dashboard')
@login_required
def api_dashboard():
    user = get_user()
    if user['role'] != 'admin': return jsonify({'error': 'Forbidden'}), 403
    db = get_db()
    total = db.execute("SELECT COUNT(*) as c FROM tournaments").fetchone()['c']
    running = db.execute("SELECT COUNT(*) as c FROM tournaments WHERE status='running'").fetchone()['c']
    open_c = db.execute("SELECT COUNT(*) as c FROM tournaments WHERE status='open'").fetchone()['c']
    users_c = db.execute("SELECT COUNT(*) as c FROM users").fetchone()['c']
    parts_c = db.execute("SELECT COUNT(*) as c FROM participants").fetchone()['c']
    finished = db.execute("SELECT COUNT(*) as c FROM tournaments WHERE status='finished'").fetchone()['c']
    games = db.execute("SELECT game, COUNT(*) as c FROM tournaments GROUP BY game ORDER BY c DESC LIMIT 5").fetchall()
    days_data = []
    for i in range(6, -1, -1):
        day = (datetime.now() - timedelta(days=i)).strftime('%Y-%m-%d')
        c = db.execute("SELECT COUNT(*) as c FROM tournaments WHERE DATE(created)=?", (day,)).fetchone()['c']
        days_data.append({'date': day, 'count': c})
    return jsonify({'total': total, 'running': running, 'open': open_c, 'finished': finished, 'users': users_c, 'participants': parts_c, 'games': [{'game': r['game'] or 'غير محدد', 'count': r['c']} for r in games], 'days': days_data})

@misc_bp.route('/api/dashboard/tournaments')
@login_required
def api_dashboard_tournaments():
    user = get_user()
    if user['role'] != 'admin': return jsonify({'error': 'Forbidden'}), 403
    page, per_page, offset = get_pagination_args()
    db = get_db()
    total = db.execute("SELECT COUNT(*) as c FROM tournaments").fetchone()['c']
    rows = db.execute("SELECT * FROM tournaments ORDER BY created DESC LIMIT ? OFFSET ?", (per_page, offset)).fetchall()
    return jsonify({'data': [fmt_tournament(r) for r in rows], 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

# ─── Activities ──────────────────────────────────────────────────────

@misc_bp.route('/api/activities')
def api_activities():
    page, per_page, offset = get_pagination_args()
    db = get_db()
    total = db.execute("SELECT COUNT(*) as c FROM activities").fetchone()['c']
    rows = db.execute('''SELECT a.*, u.username FROM activities a
        LEFT JOIN users u ON u.id = a.user_id
        ORDER BY a.created DESC LIMIT ? OFFSET ?''', (per_page, offset)).fetchall()
    return jsonify({'data': [dict(r) for r in rows], 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

# ─── Notifications ──────────────────────────────────────────────────

@misc_bp.route('/api/notifications')
@login_required
def api_notifications():
    page, per_page, offset = get_pagination_args()
    user = get_user()
    db = get_db()
    total = db.execute("SELECT COUNT(*) as c FROM notifications WHERE user_id=?", (user['id'],)).fetchone()['c']
    unread = db.execute("SELECT COUNT(*) as c FROM notifications WHERE user_id=? AND is_read=0", (user['id'],)).fetchone()['c']
    rows = db.execute('''SELECT n.*, u.username as from_username FROM notifications n
        LEFT JOIN users u ON u.id = n.from_user_id
        WHERE n.user_id=? ORDER BY n.created DESC LIMIT ? OFFSET ?''', (user['id'], per_page, offset)).fetchall()
    return jsonify({'data': [dict(r) for r in rows], 'unread': unread, 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

@misc_bp.route('/api/notifications/read', methods=['POST'])
@login_required
def api_notifications_read():
    user = get_user()
    db = get_db()
    db.execute("UPDATE notifications SET is_read=1 WHERE user_id=?", (user['id'],))
    db.commit()
    return jsonify({'ok': True})

# ─── Badges & Ranking ───────────────────────────────────────────────

@misc_bp.route('/api/badges')
def api_badges():
    seed_badges()
    db = get_db()
    rows = db.execute("SELECT * FROM badges ORDER BY min_wins").fetchall()
    return jsonify({'data': [dict(r) for r in rows]})

@misc_bp.route('/api/user/badges')
@login_required
def api_user_badges():
    user = get_user()
    compute_user_badges(user['id'])
    db = get_db()
    rows = db.execute('''SELECT b.*, ub.earned FROM user_badges ub
        JOIN badges b ON b.id = ub.badge_id
        WHERE ub.user_id=? ORDER BY ub.earned DESC''', (user['id'],)).fetchall()
    return jsonify({'data': [dict(r) for r in rows]})

@misc_bp.route('/api/badges/progress')
@login_required
def api_badges_progress():
    user = get_user()
    db = get_db()
    seed_badges()
    # Count wins per game and total
    wins_by_game = {}
    total_wins = 0
    rows = db.execute('''SELECT t.game, COUNT(*) as w FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        JOIN tournaments t ON t.id = p.tournament_id
        WHERE mb.user_id=? GROUP BY t.game''', (user['id'],)).fetchall()
    for r in rows:
        wins_by_game[r['game']] = r['w']
        total_wins += r['w']
    games_played = len(wins_by_game)
    earned_set = set(r['badge_id'] for r in
        db.execute("SELECT badge_id FROM user_badges WHERE user_id=?", (user['id'],)).fetchall())
    badgerows = db.execute("SELECT * FROM badges ORDER BY min_wins").fetchall()
    result = []
    for b in badgerows:
        if b['game']:
            current = wins_by_game.get(b['game'], 0)
        elif b['game'] == '' and b['min_wins'] == 3 and b['name'] == 'متعدد المواهب':
            current = games_played
        else:
            current = total_wins
        progress = min(100, int((current / b['min_wins']) * 100)) if b['min_wins'] > 0 else 100
        result.append({
            'id': b['id'], 'name': b['name'], 'description': b['description'],
            'icon': b['icon'], 'game': b['game'], 'min_wins': b['min_wins'],
            'current': current, 'progress': progress,
            'earned': b['id'] in earned_set,
            'remaining': max(0, b['min_wins'] - current),
        })
    # Sort: closest to earning first (highest progress among unearned), then earned
    result.sort(key=lambda x: (not x['earned'], -x['progress'] if not x['earned'] else -x['min_wins']))
    return jsonify({'data': result, 'total_wins': total_wins, 'games_played': games_played})

@misc_bp.route('/api/user/ranking')
@login_required
def api_user_ranking():
    user = get_user()
    db = get_db()
    wins = db.execute('''SELECT COUNT(*) as c FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        WHERE mb.user_id=?''', (user['id'],)).fetchone()['c']
    # User's rank among all players
    rank_row = db.execute('''SELECT COUNT(*) + 1 as rank FROM (
        SELECT mb.user_id, COUNT(m.id) as wins FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        GROUP BY mb.user_id HAVING COUNT(m.id) > ?
    )''', (wins,)).fetchone()
    rank = rank_row['rank'] if rank_row else 1
    badges = compute_user_badges(user['id'])
    return jsonify({'wins': wins, 'rank': rank, 'badge_count': len(badges)})

# ─── All Badges (public ranking) ─────────────────────────────────────

@misc_bp.route('/api/ranking')
def api_ranking():
    page, per_page, offset = get_pagination_args()
    db = get_db()
    total = db.execute('''SELECT COUNT(*) as c FROM (
        SELECT mb.user_id FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        GROUP BY mb.user_id)''').fetchone()['c']
    rows = db.execute('''SELECT mb.user_id, u.username, COUNT(m.id) as wins
        FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        JOIN users u ON u.id = mb.user_id
        GROUP BY mb.user_id ORDER BY wins DESC LIMIT ? OFFSET ?''', (per_page, offset)).fetchall()
    result = []
    for r in rows:
        badge_count = db.execute("SELECT COUNT(*) as c FROM user_badges WHERE user_id=?", (r['user_id'],)).fetchone()['c']
        result.append({'rank': offset + len(result) + 1, 'user_id': r['user_id'], 'username': r['username'], 'wins': r['wins'], 'badges': badge_count})
    return jsonify({'data': result, 'total': total, 'page': page, 'per_page': per_page, 'pages': max(1, (total + per_page - 1) // per_page)})

# ─── Profile ─────────────────────────────────────────────────────────

@misc_bp.route('/api/profile')
@login_required
def api_profile():
    user = get_user()
    db = get_db()
    tournaments = db.execute("SELECT COUNT(*) as c FROM tournaments WHERE owner_id=?", (user['id'],)).fetchone()['c']
    wins = db.execute('''SELECT COUNT(*) as c FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        WHERE mb.user_id=?''', (user['id'],)).fetchone()['c']
    # Badges
    compute_user_badges(user['id'])
    badges = db.execute('''SELECT b.*, ub.earned FROM user_badges ub
        JOIN badges b ON b.id = ub.badge_id
        WHERE ub.user_id=? ORDER BY ub.earned DESC''', (user['id'],)).fetchall()
    return jsonify({'user': fmt_user(user), 'stats': {'tournaments': tournaments, 'wins': wins}, 'badges': [dict(b) for b in badges]})

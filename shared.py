import os, math, random, sqlite3, hashlib, secrets, re
import bcrypt
from datetime import datetime, timedelta
from functools import wraps
from flask import request, jsonify, g, session, render_template

DB = os.path.join(os.path.dirname(__file__), 'bariq.db')

def get_db():
    if 'db' not in g:
        g.db = sqlite3.connect(DB)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA journal_mode=WAL")
        g.db.execute("PRAGMA foreign_keys=ON")
    return g.db

def close_db(e):
    db = g.pop('db', None)
    if db: db.close()

def init_db():
    db = get_db()
    db.executescript('''
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            email TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            role TEXT DEFAULT 'player',
            avatar TEXT,
            google_id TEXT,
            created TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS tournaments (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL,
            game TEXT NOT NULL,
            description TEXT DEFAULT '',
            format TEXT DEFAULT 'single',
            status TEXT DEFAULT 'open',
            team_size INTEGER DEFAULT 1,
            max_teams INTEGER DEFAULT 16,
            prize TEXT DEFAULT '0 $',
            start_date TEXT, start_time TEXT, end_date TEXT, end_time TEXT,
            register_before TEXT,
            owner_id INTEGER NOT NULL,
            code TEXT UNIQUE,
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (owner_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS participants (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL,
            name TEXT NOT NULL,
            owner_id INTEGER,
            seed INTEGER DEFAULT 0,
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS members (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            participant_id INTEGER NOT NULL,
            user_id INTEGER NOT NULL,
            FOREIGN KEY (participant_id) REFERENCES participants(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS matches (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL,
            round INTEGER NOT NULL,
            pos INTEGER DEFAULT 0,
            team1_id INTEGER, team2_id INTEGER,
            winner_id INTEGER, score1 INTEGER, score2 INTEGER,
            status TEXT DEFAULT 'waiting', scheduled TEXT, played TEXT,
            FOREIGN KEY (tournament_id) REFERENCES tournaments(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER, user_id INTEGER NOT NULL,
            receiver_id INTEGER, content TEXT NOT NULL,
            type TEXT DEFAULT 'chat',
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS activities (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER, action TEXT NOT NULL,
            target_type TEXT, target_id INTEGER, detail TEXT DEFAULT '',
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS notifications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, from_user_id INTEGER,
            type TEXT NOT NULL DEFAULT 'dm', message TEXT NOT NULL,
            link TEXT DEFAULT '', is_read INTEGER DEFAULT 0,
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (from_user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS tournament_questions (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL, question TEXT NOT NULL,
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS tournament_answers (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            question_id INTEGER NOT NULL, answer TEXT NOT NULL,
            application_id INTEGER, created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (question_id) REFERENCES tournament_questions(id) ON DELETE CASCADE
        );
        CREATE TABLE IF NOT EXISTS tournament_bans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            banned_by INTEGER NOT NULL, reason TEXT DEFAULT '',
            created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (banned_by) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS tournament_applications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            tournament_id INTEGER NOT NULL, user_id INTEGER NOT NULL,
            status TEXT DEFAULT 'pending', created TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (tournament_id) REFERENCES tournaments(id) ON DELETE CASCADE,
            FOREIGN KEY (user_id) REFERENCES users(id)
        );
        CREATE TABLE IF NOT EXISTS badges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL, description TEXT DEFAULT '',
            icon TEXT DEFAULT 'trophy', game TEXT DEFAULT '',
            min_wins INTEGER DEFAULT 0, created TEXT DEFAULT (datetime('now'))
        );
        CREATE TABLE IF NOT EXISTS user_badges (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER NOT NULL, badge_id INTEGER NOT NULL,
            earned TEXT DEFAULT (datetime('now')),
            FOREIGN KEY (user_id) REFERENCES users(id),
            FOREIGN KEY (badge_id) REFERENCES badges(id)
        );
        CREATE INDEX IF NOT EXISTS idx_tournaments_status ON tournaments(status);
        CREATE INDEX IF NOT EXISTS idx_tournaments_owner ON tournaments(owner_id);
        CREATE INDEX IF NOT EXISTS idx_participants_tournament ON participants(tournament_id);
        CREATE INDEX IF NOT EXISTS idx_participants_owner ON participants(owner_id);
        CREATE INDEX IF NOT EXISTS idx_matches_tournament ON matches(tournament_id);
        CREATE INDEX IF NOT EXISTS idx_matches_winner ON matches(winner_id);
        CREATE INDEX IF NOT EXISTS idx_messages_tournament ON messages(tournament_id);
        CREATE INDEX IF NOT EXISTS idx_messages_user ON messages(user_id);
        CREATE INDEX IF NOT EXISTS idx_activities_created ON activities(created);
        CREATE INDEX IF NOT EXISTS idx_notifications_user ON notifications(user_id, is_read);
        CREATE INDEX IF NOT EXISTS idx_tapp_tournament ON tournament_applications(tournament_id);
        CREATE INDEX IF NOT EXISTS idx_tq_tournament ON tournament_questions(tournament_id);
        CREATE INDEX IF NOT EXISTS idx_ta_user ON tournament_answers(tournament_id, user_id);
        CREATE INDEX IF NOT EXISTS idx_tb_tournament ON tournament_bans(tournament_id);
    ''')
    # ALTER migrations for columns added later
    for col in [('messages', 'receiver_id', 'INTEGER'),
                ('tournament_answers', 'application_id', 'INTEGER'),
                ('users', 'google_id', 'TEXT'),
                ('tournaments', 'code', 'TEXT')]:
        try:
            db.execute(f"ALTER TABLE {col[0]} ADD COLUMN {col[1]} {col[2]}")
            if col[0] == 'tournaments' and col[1] == 'code':
                db.execute("CREATE INDEX IF NOT EXISTS idx_tournaments_code ON tournaments(code)")
        except:
            pass
    # Backfill codes for existing tournaments
    rows = db.execute("SELECT id FROM tournaments WHERE code IS NULL").fetchall()
    for r in rows:
        code = _generate_tournament_code(db)
        db.execute("UPDATE tournaments SET code=? WHERE id=?", (code, r['id']))
    db.commit()

def hash_pw(p):
    return bcrypt.hashpw(p.encode('utf-8'), bcrypt.gensalt()).decode('utf-8')

def check_pw(stored, p):
    return bcrypt.checkpw(p.encode('utf-8'), stored.encode('utf-8'))

def login_required(f):
    @wraps(f)
    def wrap(*a, **kw):
        if 'user_id' not in session:
            if request.path.startswith('/api/'):
                return jsonify({'error': 'Unauthorized'}), 401
            return render_template('login.html')
        return f(*a, **kw)
    return wrap

def get_user():
    uid = session.get('user_id')
    if not uid: return None
    u = get_db().execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    return dict(u) if u else None

def parse_time(s):
    if not s: return None
    parts = s.split(':')
    if len(parts) >= 2:
        try: return int(parts[0]), int(parts[1])
        except: pass
    return None

def combine_dt(date_str, time_str):
    if not date_str: return None
    h, m = parse_time(time_str) if time_str else (0, 0)
    try:
        d = datetime.strptime(date_str[:10], '%Y-%m-%d')
        return d.replace(hour=h or 0, minute=m or 0, second=0)
    except: return None

def next_pow2(n):
    p = 1
    while p < n: p *= 2
    return p

_rl = {}
def rate_limit(limit=60, window=60):
    def dec(f):
        @wraps(f)
        def wrap(*a, **kw):
            ip = request.remote_addr or 'unknown'
            now = datetime.now().timestamp()
            key = (ip, f.__name__)
            _rl.setdefault(key, []).append(now)
            _rl[key] = [t for t in _rl[key] if now - t < window]
            if len(_rl[key]) > limit:
                return jsonify({'error': 'Too many requests'}), 429
            return f(*a, **kw)
        return wrap
    return dec

# Online status & typing (in-memory)
_online = {}
_typing = {}

def update_online(user_id):
    _online[user_id] = datetime.now().timestamp()
    cutoff = datetime.now().timestamp() - 30
    for uid in list(_online.keys()):
        if _online[uid] < cutoff: del _online[uid]

def is_online(user_id):
    return user_id in _online and _online[user_id] > datetime.now().timestamp() - 30

def is_typing(conv_key, user_id):
    key = (conv_key, user_id)
    return key in _typing and _typing[key] > datetime.now().timestamp() - 5

def log_activity(db, user_id, action, target_type=None, target_id=None, detail=''):
    db.execute("INSERT INTO activities (user_id, action, target_type, target_id, detail) VALUES (?,?,?,?,?)",
        (user_id, action, target_type, target_id, detail))
    db.commit()

def fmt_user(u):
    return {'id': u['id'], 'username': u['username'], 'email': u['email'], 'role': u['role'], 'avatar': u['avatar'], 'created': u['created']}

def _generate_tournament_code(db):
    chars = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789'
    for _ in range(100):
        code = ''.join(secrets.choice(chars) for _ in range(6))
        if not db.execute("SELECT 1 FROM tournaments WHERE code=?", (code,)).fetchone():
            return code
    return None

def fmt_tournament(t):
    return dict(t)

def fmt_participant(p):
    return dict(p)

def fmt_match(m):
    return dict(m)

def _is_owner_or_admin(tid, user):
    t = get_db().execute("SELECT * FROM tournaments WHERE id=?", (tid,)).fetchone()
    return t and (t['owner_id'] == user['id'] or user['role'] == 'admin')

def _generate_round_robin(db, tid, parts, start_dt, end_dt):
    n = len(parts)
    ids = [p['id'] for p in parts]
    total_matches = n * (n - 1) // 2
    if end_dt and end_dt > start_dt:
        span = (end_dt - start_dt).total_seconds()
        gap = span / max(total_matches, 1)
    else:
        gap = 1800
    if n % 2 == 1:
        ids.append(None); n += 1
    rounds = n - 1
    match_num = 0
    for r in range(rounds):
        mp = 0
        for i in range(n // 2):
            t1, t2 = ids[i], ids[n - 1 - i]
            if t1 and t2:
                sched = start_dt + timedelta(seconds=int(match_num * gap))
                db.execute("INSERT INTO matches (tournament_id,round,pos,team1_id,team2_id,status,scheduled) VALUES (?,?,?,?,?,'ready',?)",
                    (tid, r+1, mp, t1, t2, sched.isoformat()))
                match_num += 1; mp += 1
        ids.insert(1, ids.pop())

def _propagate_winner(db, tid, round_num, pos, winner_id):
    nround, npos = round_num + 1, pos // 2
    slot = pos % 2
    nm = db.execute("SELECT * FROM matches WHERE tournament_id=? AND round=? AND pos=?", (tid, nround, npos)).fetchone()
    if not nm: return
    if slot == 0:
        db.execute("UPDATE matches SET team1_id=? WHERE id=?", (winner_id, nm['id']))
    else:
        db.execute("UPDATE matches SET team2_id=? WHERE id=?", (winner_id, nm['id']))
    nm2 = db.execute("SELECT * FROM matches WHERE id=?", (nm['id'],)).fetchone()
    if nm2['team1_id'] and nm2['team2_id'] and nm2['status'] == 'waiting':
        db.execute("UPDATE matches SET status='ready' WHERE id=?", (nm2['id'],))

# Badge definitions (seeded on first call)
BADGE_SEEDS = [
    {'name': 'الفائز الأول', 'description': 'الفوز بأول بطولة', 'icon': 'trophy', 'game': '', 'min_wins': 1},
    {'name': 'نجم البطولة', 'description': 'الفوز بـ 5 بطولات', 'icon': 'star', 'game': '', 'min_wins': 5},
    {'name': 'أسطورة', 'description': 'الفوز بـ 20 بطولة', 'icon': 'crown', 'game': '', 'min_wins': 20},
    {'name': 'محارب Valorant', 'description': 'الفوز بـ 3 بطولات Valorant', 'icon': 'shield', 'game': 'Valorant', 'min_wins': 3},
    {'name': 'أسطورة PUBG', 'description': 'الفوز بـ 3 بطولات PUBG', 'icon': 'target', 'game': 'PUBG', 'min_wins': 3},
    {'name': 'سيد Fortnite', 'description': 'الفوز بـ 3 بطولات Fortnite', 'icon': 'lightning', 'game': 'Fortnite', 'min_wins': 3},
    {'name': 'متعدد المواهب', 'description': 'الفوز في 3 ألعاب مختلفة', 'icon': 'diamond', 'game': '', 'min_wins': 3},
]

def seed_badges():
    db = get_db()
    existing = db.execute("SELECT COUNT(*) as c FROM badges").fetchone()['c']
    if existing > 0: return
    for b in BADGE_SEEDS:
        db.execute("INSERT INTO badges (name, description, icon, game, min_wins) VALUES (?,?,?,?,?)",
            (b['name'], b['description'], b['icon'], b['game'], b['min_wins']))
    db.commit()

def compute_user_badges(user_id):
    db = get_db()
    # Count wins per game and total
    wins_by_game = {}
    total_wins = 0
    rows = db.execute('''SELECT t.game, COUNT(*) as w FROM matches m
        JOIN participants p ON p.id = m.winner_id
        JOIN members mb ON mb.participant_id = p.id
        JOIN tournaments t ON t.id = p.tournament_id
        WHERE mb.user_id=? GROUP BY t.game''', (user_id,)).fetchall()
    for r in rows:
        wins_by_game[r['game']] = r['w']
        total_wins += r['w']
    games_played = len(wins_by_game)
    badges = db.execute("SELECT * FROM badges").fetchall()
    earned = []
    for b in badges:
        if b['game']:
            if wins_by_game.get(b['game'], 0) >= b['min_wins']:
                earned.append(b)
        elif b['game'] == '' and b['min_wins'] == 3:
            if games_played >= b['min_wins']:
                earned.append(b)
        else:
            if total_wins >= b['min_wins']:
                earned.append(b)
    # Save new badges
    existing = set(r['badge_id'] for r in db.execute("SELECT badge_id FROM user_badges WHERE user_id=?", (user_id,)).fetchall())
    for b in earned:
        if b['id'] not in existing:
            db.execute("INSERT INTO user_badges (user_id, badge_id) VALUES (?,?)", (user_id, b['id']))
    db.commit()
    return earned

def get_pagination_args():
    page = request.args.get('page', 1, type=int)
    per_page = request.args.get('per_page', 20, type=int)
    per_page = min(100, max(5, per_page))
    offset = (page - 1) * per_page
    return page, per_page, offset

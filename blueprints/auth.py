import secrets, re
from flask import Blueprint, request, jsonify, session, render_template, redirect, url_for, current_app
from shared import get_db, get_user, hash_pw, check_pw, fmt_user, rate_limit, log_activity

auth_bp = Blueprint('auth', __name__)

def fe(path='/'):
    return (current_app.extensions.get('frontend_url') or 'https://your-site.netlify.app') + path

@auth_bp.route('/api/auth/register', methods=['POST'])
@rate_limit(30, 60)
def api_register():
    data = request.json
    user, mail, pw = (data.get(k, '').strip() for k in ('username', 'email', 'password'))
    if not user or not mail or not pw:
        return jsonify({'error': 'All fields required'}), 400
    if len(pw) < 6:
        return jsonify({'error': 'Password must be at least 6 characters'}), 400
    if not re.match(r'^[^@\s]+@[^@\s]+\.[^@\s]+$', mail):
        return jsonify({'error': 'Invalid email format'}), 400
    if not re.match(r'^[a-zA-Z0-9_]{3,30}$', user):
        return jsonify({'error': 'Username must be 3-30 English characters, numbers, or underscore'}), 400
    db = get_db()
    if db.execute("SELECT id FROM users WHERE username=? OR email=?", (user, mail)).fetchone():
        return jsonify({'error': 'Username or email already exists'}), 400
    cur = db.execute("INSERT INTO users (username, email, password) VALUES (?,?,?)", (user, mail, hash_pw(pw)))
    db.commit()
    session['user_id'] = cur.lastrowid
    u = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    return jsonify({'user': fmt_user(u)})

@auth_bp.route('/api/auth/login', methods=['POST'])
@rate_limit(30, 60)
def api_login():
    data = request.json
    mail, pw = data.get('email', '').strip(), data.get('password', '')
    db = get_db()
    u = db.execute("SELECT * FROM users WHERE email=?", (mail,)).fetchone()
    if not u: return jsonify({'error': 'Invalid email or password'}), 401
    try:
        valid = check_pw(u['password'], pw)
    except Exception:
        valid = False
    if not valid:
        return jsonify({'error': 'Invalid email or password'}), 401
    if not u['password'].startswith('$2b$') and not u['password'].startswith('$2a$'):
        db.execute("UPDATE users SET password=? WHERE id=?", (hash_pw(pw), u['id']))
        db.commit()
    if data.get('remember'):
        session.permanent = True
    session['user_id'] = u['id']
    return jsonify({'user': fmt_user(u)})

@auth_bp.route('/api/auth/logout', methods=['POST'])
def api_logout():
    session.clear()
    return jsonify({'ok': True})

@auth_bp.route('/api/auth/me')
def api_me():
    u = get_user()
    if not u: return jsonify({'user': None})
    return jsonify({'user': fmt_user(u)})

@auth_bp.route('/api/auth/google/login')
def api_google_login():
    if not current_app.config.get('GOOGLE_CLIENT_ID'):
        return jsonify({'error': 'Google login not configured'}), 501
    redirect_uri = url_for('auth.api_google_callback', _external=True)
    oauth = current_app.extensions.get('oauth')
    if not oauth:
        return jsonify({'error': 'OAuth not configured'}), 500
    return oauth.google.authorize_redirect(redirect_uri)

@auth_bp.route('/api/auth/google/callback')
def api_google_callback():
    oauth = current_app.extensions.get('oauth')
    if not oauth:
        return jsonify({'error': 'OAuth not configured'}), 500
    try:
        token = oauth.google.authorize_access_token()
    except Exception as e:
        return redirect(fe('/auth_error.html?error=' + str(e)))
    userinfo = token.get('userinfo')
    if not userinfo:
        try:
            userinfo = oauth.google.parse_id_token(token)
        except Exception:
            return redirect(fe('/auth_error.html?error=Failed to get user info'))
    if not userinfo or 'sub' not in userinfo:
        return redirect(fe('/auth_error.html?error=Invalid Google response'))
    google_id = userinfo['sub']
    email = userinfo.get('email', '')
    name = userinfo.get('name', google_id[:10])
    db = get_db()
    u = db.execute("SELECT * FROM users WHERE google_id=? OR email=?", (google_id, email)).fetchone()
    if not u:
        uname = re.sub(r'[^a-zA-Z0-9_]', '_', name)[:20]
        base = uname
        i = 1
        while db.execute("SELECT 1 FROM users WHERE username=?", (uname,)).fetchone():
            uname = f"{base}{i}"; i += 1
        pw = hash_pw(secrets.token_hex(16))
        cur = db.execute("INSERT INTO users (username, email, password, google_id) VALUES (?,?,?,?)",
            (uname, email, pw, google_id))
        db.commit()
        u = db.execute("SELECT * FROM users WHERE id=?", (cur.lastrowid,)).fetchone()
    session['user_id'] = u['id']
    return redirect(fe('/'))

@auth_bp.route('/api/auth/password', methods=['PUT'])
def api_change_password():
    data = request.json
    old = data.get('old_password', '')
    new = data.get('new_password', '')
    if not old or not new:
        return jsonify({'error': 'Old and new passwords required'}), 400
    if len(new) < 6:
        return jsonify({'error': 'New password must be at least 6 characters'}), 400
    user = get_user()
    if not user: return jsonify({'error': 'Unauthorized'}), 401
    if not check_pw(user['password'], old):
        return jsonify({'error': 'Current password is incorrect'}), 401
    db = get_db()
    db.execute("UPDATE users SET password=? WHERE id=?", (hash_pw(new), user['id']))
    db.commit()
    return jsonify({'ok': True})

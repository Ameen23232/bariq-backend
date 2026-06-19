import os, secrets
from datetime import timedelta
from flask import Flask, jsonify, request
from authlib.integrations.flask_client import OAuth
from flask_socketio import SocketIO
from shared import close_db, init_db
from blueprints.auth import auth_bp
from blueprints.pages import pages_bp
from blueprints.tournaments import tournaments_bp
from blueprints.chat import chat_bp
from blueprints.misc import misc_bp

app = Flask(__name__, static_folder=None, template_folder='templates')

KEY_FILE = os.path.join(os.path.dirname(__file__), '.secret_key')
if os.path.exists(KEY_FILE):
    with open(KEY_FILE) as f: app.secret_key = f.read().strip()
else:
    app.secret_key = secrets.token_hex(32)
    with open(KEY_FILE, 'w') as f: f.write(app.secret_key)

app.config['PERMANENT_SESSION_LIFETIME'] = timedelta(days=30)
app.config['SESSION_COOKIE_HTTPONLY'] = True
app.config['SESSION_COOKIE_SAMESITE'] = 'Lax'
app.config['GOOGLE_CLIENT_ID'] = os.environ.get('GOOGLE_CLIENT_ID', '')
app.config['GOOGLE_CLIENT_SECRET'] = os.environ.get('GOOGLE_CLIENT_SECRET', '')
app.config['GOOGLE_REDIRECT_URI'] = os.environ.get('GOOGLE_REDIRECT_URI', 'https://your-api.com/api/auth/google/callback')

# Frontend URL for redirects after auth
FRONTEND_URL = os.environ.get('FRONTEND_URL', 'https://your-site.netlify.app')

# OAuth
oauth = OAuth(app)
oauth.register(
    name='google',
    client_id=app.config['GOOGLE_CLIENT_ID'],
    client_secret=app.config['GOOGLE_CLIENT_SECRET'],
    server_metadata_url='https://accounts.google.com/.well-known/openid-configuration',
    client_kwargs={'scope': 'openid email profile'},
)
app.extensions['oauth'] = oauth
app.extensions['frontend_url'] = FRONTEND_URL

# CORS headers for all responses
@app.after_request
def add_cors(resp):
    origin = request.headers.get('Origin', '')
    if origin:
        resp.headers['Access-Control-Allow-Origin'] = origin
        resp.headers['Access-Control-Allow-Credentials'] = 'true'
        resp.headers['Access-Control-Allow-Headers'] = 'Content-Type,Authorization'
        resp.headers['Access-Control-Allow-Methods'] = 'GET,POST,PUT,DELETE,OPTIONS'
    if request.method == 'OPTIONS':
        resp.status_code = 200
    return resp

# Register blueprints
app.register_blueprint(auth_bp)
app.register_blueprint(pages_bp)
app.register_blueprint(tournaments_bp)
app.register_blueprint(chat_bp)
app.register_blueprint(misc_bp)

# Teardown
app.teardown_appcontext(close_db)

# Init DB on first request
with app.app_context():
    init_db()

# SocketIO
socketio = SocketIO(app, cors_allowed_origins="*")

if __name__ == '__main__':
    socketio.run(app, host='0.0.0.0', port=int(os.environ.get('PORT', 5000)), debug=False)

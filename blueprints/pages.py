from flask import Blueprint, redirect, current_app, session
from shared import login_required

pages_bp = Blueprint('pages', __name__)

def fe(path=''):
    return (current_app.extensions.get('frontend_url') or 'https://your-site.netlify.app') + path

@pages_bp.route('/')
def index():
    return redirect(fe('/welcome.html'))

@pages_bp.route('/login')
def login_page():
    return redirect(fe('/login.html'))

@pages_bp.route('/register')
def register_page():
    return redirect(fe('/register.html'))

@pages_bp.route('/tournaments')
def tournaments_page():
    return redirect(fe('/welcome.html'))

@pages_bp.route('/tournaments/<int:id>')
def tournament_page(id):
    return redirect(fe(f'/tournament.html?id={id}'))

@pages_bp.route('/tournaments/<int:id>/bracket')
def bracket_page(id):
    return redirect(fe(f'/bracket.html?id={id}'))

@pages_bp.route('/leaderboard')
def leaderboard_page():
    return redirect(fe('/leaderboard.html'))

@pages_bp.route('/chat')
def chat_page():
    return redirect(fe('/chat.html'))

@pages_bp.route('/chat/<int:tid>')
def chat_tournament_page(tid):
    return redirect(fe(f'/chat.html?tid={tid}'))

@pages_bp.route('/dashboard')
@login_required
def dashboard_page():
    return redirect(fe('/dashboard.html'))

@pages_bp.route('/create')
@login_required
def create_page():
    return redirect(fe('/create.html'))

@pages_bp.route('/profile')
@login_required
def profile_page():
    return redirect(fe('/profile.html'))

@pages_bp.route('/rankings')
def rankings_page():
    return redirect(fe('/rankings.html'))

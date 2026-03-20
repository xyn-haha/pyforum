"""
论坛网站后端 - Flask + SQLite
运行方式: python app.py
"""
import os
import sqlite3
from datetime import datetime
from functools import wraps

from flask import (Flask, render_template, request, redirect, url_for,
                   flash, session, g, jsonify)
from werkzeug.security import generate_password_hash, check_password_hash

app = Flask(__name__)
app.secret_key = 'forum-secret-key-2026'

DATABASE = 'forum.db'


# ─────────────────────── 数据库 ───────────────────────
def get_db():
    db = getattr(g, '_database', None)
    if db is None:
        db = g._database = sqlite3.connect(DATABASE)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA journal_mode=WAL")
    return db


@app.teardown_appcontext
def close_connection(exception):
    db = getattr(g, '_database', None)
    if db is not None:
        db.close()


def init_db():
    """初始化数据库表结构和默认账号"""
    with app.app_context():
        db = get_db()
        db.executescript('''
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT UNIQUE NOT NULL,
                password TEXT NOT NULL,
                role TEXT NOT NULL DEFAULT 'user',   -- user / admin / superadmin
                is_banned INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT UNIQUE NOT NULL,
                description TEXT,
                created_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS posts (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                category_id INTEGER NOT NULL,
                is_pinned INTEGER NOT NULL DEFAULT 0,
                is_locked INTEGER NOT NULL DEFAULT 0,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                views INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id),
                FOREIGN KEY(category_id) REFERENCES categories(id)
            );
            CREATE TABLE IF NOT EXISTS comments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                content TEXT NOT NULL,
                user_id INTEGER NOT NULL,
                post_id INTEGER NOT NULL,
                is_deleted INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY(user_id) REFERENCES users(id),
                FOREIGN KEY(post_id) REFERENCES posts(id)
            );
            CREATE TABLE IF NOT EXISTS announcements (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                content TEXT NOT NULL,
                created_by INTEGER NOT NULL,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );
        ''')

        # 默认分类
        categories = [('综合讨论', '什么都可以聊'), ('技术分享', '编程、科技相关'),
                      ('生活随笔', '生活点滴分享'), ('公告栏', '官方通知')]
        for name, desc in categories:
            db.execute(
                'INSERT OR IGNORE INTO categories(name,description,created_at) VALUES(?,?,?)',
                (name, desc, now()))

        # 默认超级管理员
        db.execute(
            'INSERT OR IGNORE INTO users(username,password,role,created_at) VALUES(?,?,?,?)',
            ('superadmin', generate_password_hash('super123'), 'superadmin', now()))
        # 默认管理员
        db.execute(
            'INSERT OR IGNORE INTO users(username,password,role,created_at) VALUES(?,?,?,?)',
            ('admin', generate_password_hash('admin123'), 'admin', now()))
        # 示例普通用户
        db.execute(
            'INSERT OR IGNORE INTO users(username,password,role,created_at) VALUES(?,?,?,?)',
            ('demo', generate_password_hash('demo123'), 'user', now()))

        db.commit()


def now():
    return datetime.now().strftime('%Y-%m-%d %H:%M:%S')


# ─────────────────────── 鉴权工具 ───────────────────────
def current_user():
    uid = session.get('user_id')
    if uid:
        return get_db().execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    return None


def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if not session.get('user_id'):
            flash('请先登录', 'warning')
            return redirect(url_for('login'))
        user = current_user()
        if user and user['is_banned']:
            flash('您的账号已被封禁', 'danger')
            session.clear()
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


def admin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = current_user()
        if not user or user['role'] not in ('admin', 'superadmin'):
            flash('权限不足', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated


def superadmin_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        user = current_user()
        if not user or user['role'] != 'superadmin':
            flash('需要超级管理员权限', 'danger')
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated


# ─────────────────────── 模板全局变量 ───────────────────────
@app.context_processor
def inject_globals():
    db = get_db()
    user = current_user()
    categories = db.execute('SELECT * FROM categories ORDER BY id').fetchall()
    announcements = db.execute(
        'SELECT a.*,u.username FROM announcements a JOIN users u ON a.created_by=u.id '
        'WHERE a.is_active=1 ORDER BY a.id DESC LIMIT 3').fetchall()
    return dict(cur_user=user, categories=categories, announcements=announcements)


# ═══════════════════════ 主页路由 ═══════════════════════
@app.route('/')
def index():
    db = get_db()
    cat_id = request.args.get('cat', type=int)
    page = request.args.get('page', 1, type=int)
    per_page = 15
    offset = (page - 1) * per_page

    base = ('SELECT p.*,u.username,c.name AS cat_name,'
            '(SELECT COUNT(*) FROM comments WHERE post_id=p.id AND is_deleted=0) AS reply_count '
            'FROM posts p JOIN users u ON p.user_id=u.id '
            'JOIN categories c ON p.category_id=c.id '
            'WHERE p.is_deleted=0 ')
    params = []
    if cat_id:
        base += ' AND p.category_id=? '
        params.append(cat_id)
    base_count = 'SELECT COUNT(*) FROM posts p WHERE p.is_deleted=0 '
    if cat_id:
        base_count += ' AND p.category_id=?'

    total = db.execute(base_count, params).fetchone()[0]
    posts = db.execute(
        base + ' ORDER BY p.is_pinned DESC, p.created_at DESC LIMIT ? OFFSET ?',
        params + [per_page, offset]).fetchall()

    total_pages = (total + per_page - 1) // per_page
    return render_template('index.html', posts=posts, page=page,
                           total_pages=total_pages, cat_id=cat_id)


@app.route('/post/<int:pid>')
def post_detail(pid):
    db = get_db()
    db.execute('UPDATE posts SET views=views+1 WHERE id=?', (pid,))
    db.commit()
    post = db.execute(
        'SELECT p.*,u.username,c.name AS cat_name FROM posts p '
        'JOIN users u ON p.user_id=u.id JOIN categories c ON p.category_id=c.id '
        'WHERE p.id=? AND p.is_deleted=0', (pid,)).fetchone()
    if not post:
        flash('帖子不存在或已删除', 'warning')
        return redirect(url_for('index'))
    comments = db.execute(
        'SELECT c.*,u.username FROM comments c JOIN users u ON c.user_id=u.id '
        'WHERE c.post_id=? AND c.is_deleted=0 ORDER BY c.created_at', (pid,)).fetchall()
    return render_template('post_detail.html', post=post, comments=comments)


@app.route('/new_post', methods=['GET', 'POST'])
@login_required
def new_post():
    db = get_db()
    if request.method == 'POST':
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        cat_id = request.form.get('category_id', type=int)
        if not title or not content or not cat_id:
            flash('请填写完整信息', 'warning')
        else:
            db.execute(
                'INSERT INTO posts(title,content,user_id,category_id,created_at) VALUES(?,?,?,?,?)',
                (title, content, session['user_id'], cat_id, now()))
            db.commit()
            flash('发帖成功！', 'success')
            return redirect(url_for('index'))
    return render_template('new_post.html')


@app.route('/comment/<int:pid>', methods=['POST'])
@login_required
def add_comment(pid):
    db = get_db()
    post = db.execute('SELECT * FROM posts WHERE id=? AND is_deleted=0', (pid,)).fetchone()
    if not post:
        flash('帖子不存在', 'warning')
        return redirect(url_for('index'))
    if post['is_locked']:
        flash('帖子已锁定，无法回复', 'warning')
        return redirect(url_for('post_detail', pid=pid))
    content = request.form.get('content', '').strip()
    if not content:
        flash('回复内容不能为空', 'warning')
    else:
        db.execute(
            'INSERT INTO comments(content,user_id,post_id,created_at) VALUES(?,?,?,?)',
            (content, session['user_id'], pid, now()))
        db.commit()
        flash('回复成功！', 'success')
    return redirect(url_for('post_detail', pid=pid))


# ─────────── 登录/注册/退出 ───────────
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        if not username or not password:
            flash('用户名和密码不能为空', 'warning')
        elif len(username) < 3 or len(username) > 20:
            flash('用户名长度须在 3-20 之间', 'warning')
        elif len(password) < 6:
            flash('密码长度至少 6 位', 'warning')
        else:
            db = get_db()
            existing = db.execute('SELECT id FROM users WHERE username=?', (username,)).fetchone()
            if existing:
                flash('用户名已存在', 'warning')
            else:
                db.execute(
                    'INSERT INTO users(username,password,role,created_at) VALUES(?,?,?,?)',
                    (username, generate_password_hash(password), 'user', now()))
                db.commit()
                flash('注册成功，请登录', 'success')
                return redirect(url_for('login'))
    return render_template('register.html')


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        username = request.form.get('username', '').strip()
        password = request.form.get('password', '').strip()
        db = get_db()
        user = db.execute('SELECT * FROM users WHERE username=?', (username,)).fetchone()
        if not user or not check_password_hash(user['password'], password):
            flash('用户名或密码错误', 'danger')
        elif user['is_banned']:
            flash('您的账号已被封禁', 'danger')
        else:
            session['user_id'] = user['id']
            flash(f'欢迎回来，{user["username"]}！', 'success')
            if user['role'] == 'superadmin':
                return redirect(url_for('super_dashboard'))
            elif user['role'] == 'admin':
                return redirect(url_for('admin_dashboard'))
            return redirect(url_for('index'))
    return render_template('login.html')


@app.route('/logout')
def logout():
    session.clear()
    flash('已退出登录', 'info')
    return redirect(url_for('index'))


# ═══════════════════════ 管理员后台 ═══════════════════════
@app.route('/admin')
@login_required
@admin_required
def admin_dashboard():
    db = get_db()
    stats = {
        'posts': db.execute('SELECT COUNT(*) FROM posts WHERE is_deleted=0').fetchone()[0],
        'comments': db.execute('SELECT COUNT(*) FROM comments WHERE is_deleted=0').fetchone()[0],
        'users': db.execute('SELECT COUNT(*) FROM users WHERE role="user"').fetchone()[0],
        'banned': db.execute('SELECT COUNT(*) FROM users WHERE is_banned=1').fetchone()[0],
    }
    recent_posts = db.execute(
        'SELECT p.*,u.username FROM posts p JOIN users u ON p.user_id=u.id '
        'WHERE p.is_deleted=0 ORDER BY p.created_at DESC LIMIT 10').fetchall()
    return render_template('admin.html', stats=stats, recent_posts=recent_posts)


@app.route('/admin/posts')
@login_required
@admin_required
def admin_posts():
    db = get_db()
    page = request.args.get('page', 1, type=int)
    per_page = 20
    offset = (page - 1) * per_page
    total = db.execute('SELECT COUNT(*) FROM posts').fetchone()[0]
    posts = db.execute(
        'SELECT p.*,u.username,c.name AS cat_name FROM posts p '
        'JOIN users u ON p.user_id=u.id JOIN categories c ON p.category_id=c.id '
        'ORDER BY p.created_at DESC LIMIT ? OFFSET ?', (per_page, offset)).fetchall()
    total_pages = (total + per_page - 1) // per_page
    return render_template('admin_posts.html', posts=posts, page=page, total_pages=total_pages)


@app.route('/admin/post_action', methods=['POST'])
@login_required
@admin_required
def admin_post_action():
    db = get_db()
    pid = request.form.get('post_id', type=int)
    action = request.form.get('action')
    if action == 'delete':
        db.execute('UPDATE posts SET is_deleted=1 WHERE id=?', (pid,))
        flash('帖子已删除', 'success')
    elif action == 'restore':
        db.execute('UPDATE posts SET is_deleted=0 WHERE id=?', (pid,))
        flash('帖子已恢复', 'success')
    elif action == 'pin':
        db.execute('UPDATE posts SET is_pinned=1 WHERE id=?', (pid,))
        flash('帖子已置顶', 'success')
    elif action == 'unpin':
        db.execute('UPDATE posts SET is_pinned=0 WHERE id=?', (pid,))
        flash('已取消置顶', 'success')
    elif action == 'lock':
        db.execute('UPDATE posts SET is_locked=1 WHERE id=?', (pid,))
        flash('帖子已锁定', 'success')
    elif action == 'unlock':
        db.execute('UPDATE posts SET is_locked=0 WHERE id=?', (pid,))
        flash('帖子已解锁', 'success')
    db.commit()
    return redirect(url_for('admin_posts'))


@app.route('/admin/users')
@login_required
@admin_required
def admin_users():
    db = get_db()
    page = request.args.get('page', 1, type=int)
    per_page = 20
    offset = (page - 1) * per_page
    total = db.execute('SELECT COUNT(*) FROM users WHERE role="user"').fetchone()[0]
    users = db.execute(
        'SELECT * FROM users WHERE role="user" ORDER BY created_at DESC LIMIT ? OFFSET ?',
        (per_page, offset)).fetchall()
    total_pages = (total + per_page - 1) // per_page
    return render_template('admin_users.html', users=users, page=page, total_pages=total_pages)


@app.route('/admin/user_action', methods=['POST'])
@login_required
@admin_required
def admin_user_action():
    db = get_db()
    uid = request.form.get('user_id', type=int)
    action = request.form.get('action')
    # 防止操作管理员账号
    target = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if target and target['role'] in ('admin', 'superadmin'):
        flash('无法操作管理员账号', 'danger')
        return redirect(url_for('admin_users'))
    if action == 'ban':
        db.execute('UPDATE users SET is_banned=1 WHERE id=?', (uid,))
        flash('用户已封禁', 'success')
    elif action == 'unban':
        db.execute('UPDATE users SET is_banned=0 WHERE id=?', (uid,))
        flash('用户已解封', 'success')
    db.commit()
    return redirect(url_for('admin_users'))


# ═══════════════════════ 超级管理员 ═══════════════════════
@app.route('/super')
@login_required
@superadmin_required
def super_dashboard():
    db = get_db()
    stats = {
        'total_users': db.execute('SELECT COUNT(*) FROM users').fetchone()[0],
        'admins': db.execute('SELECT COUNT(*) FROM users WHERE role="admin"').fetchone()[0],
        'total_posts': db.execute('SELECT COUNT(*) FROM posts').fetchone()[0],
        'total_comments': db.execute('SELECT COUNT(*) FROM comments').fetchone()[0],
    }
    admins = db.execute(
        'SELECT * FROM users WHERE role IN ("admin","superadmin") ORDER BY role DESC, created_at'
    ).fetchall()
    announcements = db.execute(
        'SELECT a.*,u.username FROM announcements a JOIN users u ON a.created_by=u.id '
        'ORDER BY a.created_at DESC LIMIT 10').fetchall()
    return render_template('super.html', stats=stats, admins=admins, announcements=announcements)


@app.route('/super/add_admin', methods=['POST'])
@login_required
@superadmin_required
def super_add_admin():
    db = get_db()
    username = request.form.get('username', '').strip()
    password = request.form.get('password', '').strip()
    if not username or not password:
        flash('用户名和密码不能为空', 'warning')
    elif len(password) < 6:
        flash('密码长度至少 6 位', 'warning')
    else:
        existing = db.execute('SELECT id FROM users WHERE username=?', (username,)).fetchone()
        if existing:
            # 提升已有用户为管理员
            db.execute('UPDATE users SET role="admin" WHERE username=?', (username,))
            flash(f'用户 {username} 已提升为管理员', 'success')
        else:
            db.execute(
                'INSERT INTO users(username,password,role,created_at) VALUES(?,?,?,?)',
                (username, generate_password_hash(password), 'admin', now()))
            flash(f'管理员账号 {username} 创建成功', 'success')
        db.commit()
    return redirect(url_for('super_dashboard'))


@app.route('/super/remove_admin', methods=['POST'])
@login_required
@superadmin_required
def super_remove_admin():
    db = get_db()
    uid = request.form.get('user_id', type=int)
    target = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if not target:
        flash('用户不存在', 'warning')
    elif target['role'] == 'superadmin':
        flash('无法降级超级管理员', 'danger')
    else:
        db.execute('UPDATE users SET role="user" WHERE id=?', (uid,))
        db.commit()
        flash(f'已移除管理员 {target["username"]} 的权限', 'success')
    return redirect(url_for('super_dashboard'))


@app.route('/super/reset_password', methods=['POST'])
@login_required
@superadmin_required
def super_reset_password():
    db = get_db()
    uid = request.form.get('user_id', type=int)
    new_pwd = request.form.get('new_password', '').strip()
    if len(new_pwd) < 6:
        flash('密码长度至少 6 位', 'warning')
    else:
        db.execute('UPDATE users SET password=? WHERE id=?',
                   (generate_password_hash(new_pwd), uid))
        db.commit()
        flash('密码已重置', 'success')
    return redirect(url_for('super_dashboard'))


@app.route('/super/announcement', methods=['POST'])
@login_required
@superadmin_required
def super_announcement():
    db = get_db()
    action = request.form.get('action')
    if action == 'add':
        title = request.form.get('title', '').strip()
        content = request.form.get('content', '').strip()
        if title and content:
            db.execute(
                'INSERT INTO announcements(title,content,created_by,created_at) VALUES(?,?,?,?)',
                (title, content, session['user_id'], now()))
            db.commit()
            flash('公告已发布', 'success')
        else:
            flash('标题和内容不能为空', 'warning')
    elif action == 'toggle':
        aid = request.form.get('ann_id', type=int)
        ann = db.execute('SELECT * FROM announcements WHERE id=?', (aid,)).fetchone()
        if ann:
            db.execute('UPDATE announcements SET is_active=? WHERE id=?',
                       (0 if ann['is_active'] else 1, aid))
            db.commit()
            flash('公告状态已更新', 'success')
    elif action == 'delete':
        aid = request.form.get('ann_id', type=int)
        db.execute('DELETE FROM announcements WHERE id=?', (aid,))
        db.commit()
        flash('公告已删除', 'success')
    return redirect(url_for('super_dashboard'))


@app.route('/super/all_users')
@login_required
@superadmin_required
def super_all_users():
    db = get_db()
    page = request.args.get('page', 1, type=int)
    per_page = 20
    offset = (page - 1) * per_page
    total = db.execute('SELECT COUNT(*) FROM users').fetchone()[0]
    users = db.execute(
        'SELECT * FROM users ORDER BY role DESC, created_at DESC LIMIT ? OFFSET ?',
        (per_page, offset)).fetchall()
    total_pages = (total + per_page - 1) // per_page
    return render_template('super_users.html', users=users, page=page, total_pages=total_pages)


@app.route('/super/user_action', methods=['POST'])
@login_required
@superadmin_required
def super_user_action():
    db = get_db()
    uid = request.form.get('user_id', type=int)
    action = request.form.get('action')
    target = db.execute('SELECT * FROM users WHERE id=?', (uid,)).fetchone()
    if not target:
        flash('用户不存在', 'warning')
        return redirect(url_for('super_all_users'))
    me = current_user()
    if target['id'] == me['id']:
        flash('不能操作自己的账号', 'danger')
        return redirect(url_for('super_all_users'))
    if action == 'ban':
        if target['role'] == 'superadmin':
            flash('无法封禁超级管理员', 'danger')
        else:
            db.execute('UPDATE users SET is_banned=1 WHERE id=?', (uid,))
            db.commit()
            flash(f'用户 {target["username"]} 已封禁', 'success')
    elif action == 'unban':
        db.execute('UPDATE users SET is_banned=0 WHERE id=?', (uid,))
        db.commit()
        flash(f'用户 {target["username"]} 已解封', 'success')
    elif action == 'delete':
        if target['role'] == 'superadmin':
            flash('无法删除超级管理员', 'danger')
        else:
            db.execute('DELETE FROM users WHERE id=?', (uid,))
            db.commit()
            flash(f'用户 {target["username"]} 已删除', 'success')
    return redirect(url_for('super_all_users'))


# ─────────────────────── 启动 ───────────────────────
if __name__ == '__main__':
    init_db()
    print("\n" + "="*55)
    print("  🎉 论坛网站已启动！")
    print("  👉 访问地址: http://127.0.0.1:5000")
    print("  📋 默认账号:")
    print("     超级管理员: superadmin / super123")
    print("     管理员:     admin / admin123")
    print("     普通用户:   demo / demo123")
    print("="*55 + "\n")
    app.run(debug=True, port=5000)

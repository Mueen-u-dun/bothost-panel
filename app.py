import os, re, zipfile, subprocess, shutil, sqlite3, time, sys
from flask import Flask, request, redirect, url_for, session, flash, render_template_string
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = "bothost-secret-key-12345"

DB = "panel.db"
BOT_DIR = "bots"
os.makedirs(BOT_DIR, exist_ok=True)

# ================= DATABASE =================
def init_db():
    con = sqlite3.connect(DB)
    c = con.cursor()
    c.execute("""CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        email TEXT UNIQUE,
        password TEXT,
        role TEXT DEFAULT 'user',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    c.execute("""CREATE TABLE IF NOT EXISTS bots(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER,
        name TEXT,
        folder TEXT,
        status TEXT DEFAULT 'stopped',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP)""")
    # Default Admin (Gmail + Password)
    c.execute("SELECT id FROM users WHERE email='admin@gmail.com'")
    if not c.fetchone():
        c.execute("INSERT INTO users(email,password,role) VALUES(?,?,?)",
                  ("admin@gmail.com", generate_password_hash("Admin@1234"), "admin"))
    con.commit()
    con.close()

init_db()
bot_procs = {}

# ================= HELPERS =================
def valid_password(p):
    return (len(p) >= 8 and re.search(r"[a-z]", p) and re.search(r"[A-Z]", p)
            and re.search(r"[0-9]", p) and re.search(r"[^A-Za-z0-9]", p))

def find_entry(folder):
    for f in ("main.py", "bot.py", "app.py"):
        p = os.path.join(folder, f)
        if os.path.exists(p): return p
    for f in ("index.js", "bot.js"):
        p = os.path.join(folder, f)
        if os.path.exists(p): return p
    return None

# ================= INLINE HTML TEMPLATES =================
BASE = """
<!DOCTYPE html><html><head><meta charset="UTF-8"><title>BotHost Panel</title>
<style>
*{box-sizing:border-box;margin:0;padding:0;font-family:sans-serif}
body{background:#0f172a;color:#e2e8f0;min-height:100vh}
nav{background:#1e293b;padding:12px 24px;display:flex;justify-content:space-between;align-items:center;border-bottom:1px solid #334155}
nav a{color:#94a3b8;text-decoration:none;margin-left:16px;font-size:14px}
nav a:hover{color:#fff}
.brand{font-weight:700;color:#38bdf8;font-size:18px}
.container{max-width:1000px;margin:0 auto;padding:24px}
.card{background:#1e293b;border-radius:10px;padding:20px;margin-bottom:16px;border:1px solid #334155}
.btn{background:#3b82f6;color:#fff;border:none;padding:8px 16px;border-radius:6px;cursor:pointer;font-size:14px}
.btn:hover{background:#2563eb}.btn-danger{background:#ef4444}.btn-danger:hover{background:#dc2626}
.btn-success{background:#22c55e}.btn-success:hover{background:#16a34a}
.btn-sm{padding:4px 10px;font-size:12px}
input{width:100%;padding:10px;border-radius:6px;border:1px solid #334155;background:#0f172a;color:#e2e8f0;margin-bottom:10px;font-size:14px}
label{font-size:13px;color:#94a3b8;display:block;margin-bottom:4px}
.flash{background:#1e40af;padding:10px;border-radius:6px;margin-bottom:12px;font-size:14px}
table{width:100%;border-collapse:collapse;font-size:14px}
th,td{text-align:left;padding:10px;border-bottom:1px solid #334155}
th{color:#94a3b8}.status-running{color:#22c55e}.status-stopped{color:#94a3b8}
.badge{display:inline-block;padding:2px 8px;border-radius:12px;font-size:11px;background:#334155}
.badge-admin{background:#7c3aed}
h1{font-size:22px;margin-bottom:16px}h2{font-size:16px;margin-bottom:12px}
</style></head><body>
<nav><span class="brand">🚀 BotHost</span><div>
{% if session.user_id %}
  <a href="{{ url_for('dashboard') }}">Dashboard</a>
  {% if session.role == 'admin' %}<a href="{{ url_for('admin') }}">👑 Admin</a>{% endif %}
  <a href="{{ url_for('logout') }}">Logout ({{ session.email }})</a>
{% else %}
  <a href="{{ url_for('login') }}">Login</a>
  <a href="{{ url_for('register') }}">Register</a>
{% endif %}
</div></nav>
<div class="container">
{% for m in get_flashed_messages() %}<div class="flash">{{ m }}</div>{% endfor %}
"""

LOGIN_HTML = BASE + """
<div class="card" style="max-width:400px;margin:60px auto">
<h1>Login</h1>
<form method="post">
<label>Email</label><input type="email" name="email" required>
<label>Password</label><input type="password" name="password" required>
<button class="btn" type="submit">Login</button>
</form>
<p style="margin-top:12px;font-size:13px">No account? <a href="{{ url_for('register') }}" style="color:#38bdf8">Register</a></p>
</div></div></body></html>
"""

REGISTER_HTML = BASE + """
<div class="card" style="max-width:400px;margin:60px auto">
<h1>Register</h1>
<form method="post">
<label>Email</label><input type="email" name="email" required>
<label>Password</label><input type="password" name="password" required>
<p style="font-size:12px;color:#94a3b8;margin-bottom:10px">Min 8 chars + 1 Upper + 1 Lower + 1 Number + 1 Special</p>
<button class="btn" type="submit">Create Account</button>
</form>
<p style="margin-top:12px;font-size:13px">Have account? <a href="{{ url_for('login') }}" style="color:#38bdf8">Login</a></p>
</div></div></body></html>
"""

DASHBOARD_HTML = BASE + """
<h1>My Bots</h1>
{% if is_admin %}<p style="color:#a78bfa;font-size:13px;margin-bottom:12px">👑 Admin — Unlimited bots allowed</p>
{% else %}<p style="color:#94a3b8;font-size:13px;margin-bottom:12px">Free Plan: <b>Only 1 bot</b> allowed</p>{% endif %}

<div class="card">
<h2>Upload New Bot (.zip)</h2>
<form method="post" action="{{ url_for('upload') }}" enctype="multipart/form-data">
<label>Bot Name</label><input type="text" name="name" placeholder="my-bot" required>
<label>Bot ZIP File</label><input type="file" name="file" accept=".zip" required>
<p style="font-size:12px;color:#94a3b8;margin-bottom:10px">ZIP ke andar main.py / bot.py / app.py / index.js aur requirements.txt ho</p>
<button class="btn" type="submit">Upload</button>
</form>
</div>

<div class="card">
<h2>Your Bots</h2>
{% if bots %}
<table><tr><th>Name</th><th>Status</th><th>Created</th><th>Actions</th></tr>
{% for b in bots %}
<tr>
<td>{{ b[1] }}</td>
<td class="status-{{ b[2] }}">● {{ b[2] }}</td>
<td style="font-size:12px;color:#94a3b8">{{ b[3][:16] }}</td>
<td>
{% if b[2] != 'running' %}
<form method="post" action="{{ url_for('start_bot', bot_id=b[0]) }}" style="display:inline"><button class="btn btn-success btn-sm">▶ Start</button></form>
{% else %}
<form method="post" action="{{ url_for('stop_bot', bot_id=b[0]) }}" style="display:inline"><button class="btn btn-sm">■ Stop</button></form>
{% endif %}
<form method="post" action="{{ url_for('delete_bot', bot_id=b[0]) }}" style="display:inline" onsubmit="return confirm('Delete bot?')"><button class="btn btn-danger btn-sm">🗑 Delete</button></form>
</td></tr>{% endfor %}
</table>
{% else %}<p style="color:#94a3b8">No bots yet.</p>{% endif %}
</div></div></body></html>
"""

ADMIN_HTML = BASE + """
<h1>👑 Admin Panel</h1>
<div class="card">
<h2>All Bots ({{ bots|length }})</h2>
<table><tr><th>ID</th><th>Name</th><th>Owner</th><th>Status</th><th>Created</th><th>Action</th></tr>
{% for b in bots %}
<tr>
<td>{{ b[0] }}</td><td>{{ b[1] }}</td><td>{{ b[2] }}</td>
<td class="status-{{ b[3] }}">● {{ b[3] }}</td>
<td style="font-size:12px;color:#94a3b8">{{ b[4][:16] }}</td>
<td><form method="post" action="{{ url_for('delete_bot', bot_id=b[0]) }}" style="display:inline" onsubmit="return confirm('Delete?')"><button class="btn btn-danger btn-sm">Delete</button></form></td>
</tr>{% endfor %}
</table>
</div>

<div class="card">
<h2>All Users ({{ users|length }})</h2>
<table><tr><th>ID</th><th>Email</th><th>Role</th><th>Joined</th><th>Action</th></tr>
{% for u in users %}
<tr>
<td>{{ u[0] }}</td><td>{{ u[1] }}</td>
<td>{% if u[2]=='admin' %}<span class="badge badge-admin">admin</span>{% else %}<span class="badge">user</span>{% endif %}</td>
<td style="font-size:12px;color:#94a3b8">{{ u[3][:16] }}</td>
<td>{% if u[2] != 'admin' %}
<form method="post" action="{{ url_for('delete_user', uid=u[0]) }}" style="display:inline" onsubmit="return confirm('Delete user + bots?')"><button class="btn btn-danger btn-sm">Delete</button></form>
{% else %}<span style="font-size:12px;color:#94a3b8">protected</span>{% endif %}</td>
</tr>{% endfor %}
</table>
</div></div></body></html>
"""

# ================= AUTH ROUTES =================
@app.route("/")
def index():
    return redirect(url_for("dashboard") if "user_id" in session else url_for("login"))

@app.route("/register", methods=["GET", "POST"])
def register():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        pwd = request.form["password"]
        if not valid_password(pwd):
            flash("Password: min 8 chars + upper + lower + number + special")
            return render_template_string(REGISTER_HTML)
        con = sqlite3.connect(DB); c = con.cursor()
        try:
            c.execute("INSERT INTO users(email,password,role) VALUES(?,?,?)",
                      (email, generate_password_hash(pwd), "user"))
            con.commit()
            flash("Account created! Please login.")
            return redirect(url_for("login"))
        except sqlite3.IntegrityError:
            flash("Email already registered")
        finally:
            con.close()
    return render_template_string(REGISTER_HTML)

@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        email = request.form["email"].strip().lower()
        pwd = request.form["password"]
        con = sqlite3.connect(DB); c = con.cursor()
        c.execute("SELECT id,email,password,role FROM users WHERE email=?", (email,))
        row = c.fetchone(); con.close()
        if row and check_password_hash(row[2], pwd):
            session["user_id"], session["email"], session["role"] = row[0], row[1], row[3]
            return redirect(url_for("dashboard"))
        flash("Invalid email or password")
    return render_template_string(LOGIN_HTML)

@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))

# ================= DASHBOARD & BOT MANAGEMENT =================
@app.route("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect(url_for("login"))
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("SELECT id,name,status,created_at FROM bots WHERE user_id=? ORDER BY id DESC", (session["user_id"],))
    bots = c.fetchall(); con.close()
    return render_template_string(DASHBOARD_HTML, bots=bots, is_admin=(session["role"] == "admin"))

@app.route("/upload", methods=["POST"])
def upload():
    if "user_id" not in session:
        return redirect(url_for("login"))
    con = sqlite3.connect(DB); c = con.cursor()
    # Normal user = 1 bot limit, Admin = unlimited
    if session["role"] != "admin":
        c.execute("SELECT COUNT(*) FROM bots WHERE user_id=?", (session["user_id"],))
        if c.fetchone()[0] >= 1:
            con.close()
            flash("⚠️ Free plan: Only 1 bot allowed. Delete existing bot first.")
            return redirect(url_for("dashboard"))

    f = request.files.get("file")
    name = request.form.get("name", "bot").strip() or "bot"
    if not f or not f.filename.lower().endswith(".zip"):
        flash("Please upload a .zip file")
        return redirect(url_for("dashboard"))

    safe = f"{secure_filename(name)}_{int(time.time())}"
    folder = os.path.join(BOT_DIR, safe)
    os.makedirs(folder, exist_ok=True)
    zpath = os.path.join(folder, "bot.zip")
    f.save(zpath)
    try:
        with zipfile.ZipFile(zpath) as z:
            z.extractall(folder)
    except Exception:
        shutil.rmtree(folder, ignore_errors=True)
        flash("Invalid zip file")
        return redirect(url_for("dashboard"))
    os.remove(zpath)

    c.execute("INSERT INTO bots(user_id,name,folder,status) VALUES(?,?,?,?)",
              (session["user_id"], name, safe, "stopped"))
    con.commit(); con.close()
    flash("Bot uploaded ✅ — click Start to run.")
    return redirect(url_for("dashboard"))

def _get_bot(bot_id):
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("SELECT user_id,folder FROM bots WHERE id=?", (bot_id,))
    row = c.fetchone(); con.close()
    return row

@app.route("/start/<int:bot_id>", methods=["POST"])
def start_bot(bot_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    row = _get_bot(bot_id)
    if not row or (row[0] != session["user_id"] and session["role"] != "admin"):
        flash("Not allowed"); return redirect(url_for("dashboard"))
    folder = os.path.join(BOT_DIR, row[1])
    entry = find_entry(folder)
    if not entry:
        flash("No entry file (main.py / bot.py / index.js) found in zip")
        return redirect(url_for("dashboard"))
    if bot_id in bot_procs and bot_procs[bot_id].poll() is None:
        flash("Already running"); return redirect(url_for("dashboard"))
    req = os.path.join(folder, "requirements.txt")
    if os.path.exists(req):
        subprocess.run([sys.executable, "-m", "pip", "install", "-q", "-r", req], check=False)
    cmd = [sys.executable, entry] if entry.endswith(".py") else ["node", entry]
    log = open(os.path.join(folder, "log.txt"), "a")
    proc = subprocess.Popen(cmd, cwd=folder, stdout=log, stderr=subprocess.STDOUT)
    bot_procs[bot_id] = proc
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("UPDATE bots SET status='running' WHERE id=?", (bot_id,))
    con.commit(); con.close()
    flash("Bot started ▶")
    return redirect(url_for("dashboard"))

@app.route("/stop/<int:bot_id>", methods=["POST"])
def stop_bot(bot_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    row = _get_bot(bot_id)
    if not row or (row[0] != session["user_id"] and session["role"] != "admin"):
        flash("Not allowed"); return redirect(url_for("dashboard"))
    proc = bot_procs.pop(bot_id, None)
    if proc and proc.poll() is None:
        proc.terminate()
        try: proc.wait(timeout=5)
        except Exception: proc.kill()
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("UPDATE bots SET status='stopped' WHERE id=?", (bot_id,))
    con.commit(); con.close()
    flash("Bot stopped ■")
    return redirect(url_for("dashboard"))

@app.route("/delete/<int:bot_id>", methods=["POST"])
def delete_bot(bot_id):
    if "user_id" not in session:
        return redirect(url_for("login"))
    row = _get_bot(bot_id)
    if not row:
        return redirect(url_for("dashboard"))
    if session["role"] != "admin" and row[0] != session["user_id"]:
        flash("Not allowed"); return redirect(url_for("dashboard"))
    proc = bot_procs.pop(bot_id, None)
    if proc and proc.poll() is None:
        proc.terminate()
    shutil.rmtree(os.path.join(BOT_DIR, row[1]), ignore_errors=True)
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("DELETE FROM bots WHERE id=?", (bot_id,))
    con.commit(); con.close()
    flash("Bot deleted 🗑")
    return redirect(url_for("dashboard"))

# ================= ADMIN PANEL =================
@app.route("/admin")
def admin():
    if session.get("role") != "admin":
        return redirect(url_for("login"))
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("""SELECT b.id,b.name,u.email,b.status,b.created_at
                 FROM bots b JOIN users u ON b.user_id=u.id ORDER BY b.id DESC""")
    bots = c.fetchall()
    c.execute("SELECT id,email,role,created_at FROM users ORDER BY id DESC")
    users = c.fetchall(); con.close()
    return render_template_string(ADMIN_HTML, bots=bots, users=users)

@app.route("/admin/delete-user/<int:uid>", methods=["POST"])
def delete_user(uid):
    if session.get("role") != "admin":
        return redirect(url_for("login"))
    con = sqlite3.connect(DB); c = con.cursor()
    c.execute("SELECT id,folder FROM bots WHERE user_id=?", (uid,))
    for bid, folder in c.fetchall():
        proc = bot_procs.pop(bid, None)
        if proc and proc.poll() is None: proc.terminate()
        shutil.rmtree(os.path.join(BOT_DIR, folder), ignore_errors=True)
    c.execute("DELETE FROM bots WHERE user_id=?", (uid,))
    c.execute("DELETE FROM users WHERE id=? AND role!='admin'", (uid,))
    con.commit(); con.close()
    flash("User deleted")
    return redirect(url_for("admin"))

if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000, debug=False)
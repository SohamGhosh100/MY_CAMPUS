from flask import (
    Flask, request, redirect, url_for,
    session, render_template_string,
    flash, jsonify
)
import sqlite3
from openpyxl import load_workbook
from werkzeug.utils import secure_filename
from datetime import datetime
from functools import wraps
from werkzeug.security import (
    generate_password_hash,
    check_password_hash
)

# ============================================================
# MYCAMPUS
# Smart Campus Safety & Assistance System
# ============================================================

app = Flask(__name__)

# IMPORTANT:
# Production use-এর আগে এই secret key অবশ্যই পরিবর্তন করবে।
app.secret_key = "mycampus_secret_key_change_this"

DATABASE = "mycampus.db"

# ============================================================
# COLLEGE MAP SETTINGS
# ============================================================
# Your SVIET campus address / Google Maps search location.
# The official SVIET site lists the campus at Village Ramnagar,
# Near Banur, Tehsil Rajpura, Patiala, Punjab.
COLLEGE_NAME = "Swami Vivekanand Institute of Engineering & Technology (SVIET)"
COLLEGE_ADDRESS = "Village Ramnagar, Near Banur, Tehsil Rajpura, Patiala, Punjab 140601"
COLLEGE_GOOGLE_MAPS_URL = (
    "https://www.google.com/maps/search/?api=1&query="
    "Swami+Vivekanand+Institute+of+Engineering+%26+Technology+"
    "GMJG%2B78J+Ramnagar+Banur+Punjab"
)

# Approximate campus-area fallback only.
# The exact user GPS/SOS coordinates always take priority.
COLLEGE_FALLBACK_LAT = 30.55
COLLEGE_FALLBACK_LON = 76.72
COLLEGE_FALLBACK_ZOOM = 15


def google_maps_url_for(lat, lon):
    """Create a Google Maps URL for exact GPS coordinates."""
    if lat is None or lon is None:
        return ""
    try:
        return (
            "https://www.google.com/maps/search/?api=1&query="
            f"{float(lat):.7f},{float(lon):.7f}"
        )
    except (TypeError, ValueError):
        return ""


# ============================================================
# DATABASE CONNECTION
# ============================================================

def get_db():
    conn = sqlite3.connect(DATABASE)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


# ============================================================
# DATABASE INITIALIZATION
# ============================================================

def init_db():

    conn = get_db()
    cur = conn.cursor()

    # ========================================================
    # USERS
    # ========================================================

    cur.execute("""
        CREATE TABLE IF NOT EXISTS users (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            name TEXT NOT NULL,

            admission_number TEXT UNIQUE,

            username TEXT UNIQUE,

            email TEXT UNIQUE,

            date_of_birth TEXT,

            password TEXT NOT NULL,

            role TEXT NOT NULL DEFAULT 'student',

            created_at TEXT NOT NULL
        )
    """)

    # ========================================================
    # REPORTS
    # ========================================================

    cur.execute("""
        CREATE TABLE IF NOT EXISTS reports (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            user_id INTEGER,

            category TEXT NOT NULL,

            report_type TEXT NOT NULL,

            name TEXT NOT NULL,

            item_name TEXT,

            item_category TEXT,

            location TEXT,

            latitude REAL,

            longitude REAL,

            description TEXT,

            image TEXT,

            priority TEXT DEFAULT 'Medium',

            status TEXT DEFAULT 'Active',

            created_at TEXT NOT NULL,

            FOREIGN KEY(user_id)
            REFERENCES users(id)
            ON DELETE CASCADE
        )
    """)

    # ========================================================
    # HISTORY
    # ========================================================

    cur.execute("""
        CREATE TABLE IF NOT EXISTS history (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            report_id INTEGER,

            action TEXT,

            created_at TEXT NOT NULL,

            FOREIGN KEY(report_id)
            REFERENCES reports(id)
            ON DELETE CASCADE
        )
    """)

    # ========================================================
    # NOTIFICATIONS
    # ========================================================

    cur.execute("""
        CREATE TABLE IF NOT EXISTS notifications (

            id INTEGER PRIMARY KEY AUTOINCREMENT,

            user_id INTEGER,

            message TEXT,

            is_read INTEGER DEFAULT 0,

            created_at TEXT NOT NULL,

            FOREIGN KEY(user_id)
            REFERENCES users(id)
            ON DELETE CASCADE
        )
    """)

    conn.commit()

    # ========================================================
    # DATABASE MIGRATION
    # ========================================================
    # Older MyCampus versions had: email TEXT UNIQUE NOT NULL.
    # Email is no longer used by the data-entry form, so the old
    # NOT NULL constraint must be removed. SQLite cannot directly
    # change NOT NULL on an existing column, therefore we rebuild
    # the users table while preserving all existing user IDs/data.
    columns_info = conn.execute("PRAGMA table_info(users)").fetchall()
    columns = [row[1] for row in columns_info]
    email_info = next((row for row in columns_info if row[1] == "email"), None)

    if "date_of_birth" not in columns:
        conn.execute("ALTER TABLE users ADD COLUMN date_of_birth TEXT")
        conn.commit()
        columns_info = conn.execute("PRAGMA table_info(users)").fetchall()
        columns = [row[1] for row in columns_info]
        email_info = next((row for row in columns_info if row[1] == "email"), None)

    if email_info is not None and int(email_info[3]) == 1:
        # Turn foreign-key checks off only for this controlled SQLite
        # table migration. They are enabled again immediately after.
        conn.commit()
        conn.execute("PRAGMA foreign_keys = OFF")
        try:
            conn.execute("""
                CREATE TABLE users_new (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    name TEXT NOT NULL,
                    admission_number TEXT UNIQUE,
                    username TEXT UNIQUE,
                    email TEXT UNIQUE,
                    date_of_birth TEXT,
                    password TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'student',
                    created_at TEXT NOT NULL
                )
            """)

            conn.execute("""
                INSERT INTO users_new
                (id, name, admission_number, username, email, date_of_birth, password, role, created_at)
                SELECT
                    id, name, admission_number, username, email, date_of_birth, password, role, created_at
                FROM users
            """)

            conn.execute("DROP TABLE users")
            conn.execute("ALTER TABLE users_new RENAME TO users")
            conn.commit()
        finally:
            conn.execute("PRAGMA foreign_keys = ON")

    # Remove legacy Administrator/Super-Admin accounts.
    # The application now uses only Student and Admin roles.
    conn.execute("DELETE FROM users WHERE role='administrator'")
    conn.commit()

    # ========================================================
    # DEFAULT ADMIN
    # ========================================================

    admin = conn.execute("""
        SELECT *
        FROM users
        WHERE role='admin'
        LIMIT 1
    """).fetchone()

    if not admin:

        conn.execute("""
            INSERT INTO users
            (
                name,
                username,
                password,
                role,
                created_at
            )
            VALUES (?,?,?,?,?)
        """, (
            "MyCampus Admin",
            "admin",
            generate_password_hash("admin123"),
            "admin",
            datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ))

    # ========================================================
    # DEFAULT STUDENT
    # ========================================================

    student = conn.execute("""
        SELECT *
        FROM users
        WHERE role='student'
        LIMIT 1
    """).fetchone()

    if not student:

        conn.execute("""
            INSERT INTO users
            (
                name,
                admission_number,
                password,
                role,
                created_at
            )
            VALUES (?,?,?,?,?)
        """, (
            "Student",
            "student",
            generate_password_hash("student123"),
            "student",
            datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        ))

    conn.commit()
    conn.close()


# ============================================================
# AUTH HELPERS
# ============================================================

def login_required():
    return "user_id" in session


def admin_required():
    return (
        "user_id" in session
        and
        session.get("role") == "admin"
    )


# ============================================================
# NOTIFICATION HELPER
# ============================================================

def add_notification(user_id, message):

    if not user_id:
        return

    conn = get_db()

    conn.execute("""
        INSERT INTO notifications
        (
            user_id,
            message,
            created_at
        )
        VALUES (?,?,?)
    """, (
        user_id,
        message,
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ))

    conn.commit()
    conn.close()


# ============================================================
# HISTORY HELPER
# ============================================================

def add_history(report_id, action):

    if not report_id:
        return

    conn = get_db()

    conn.execute("""
        INSERT INTO history
        (
            report_id,
            action,
            created_at
        )
        VALUES (?,?,?)
    """, (
        report_id,
        action,
        datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    ))

    conn.commit()
    conn.close()


# ============================================================
# SMART LOST & FOUND MATCHING
# ============================================================

def calculate_match(lost, found):

    score = 0

    lost_name = (
        lost["item_name"] or ""
    ).strip().lower()

    found_name = (
        found["item_name"] or ""
    ).strip().lower()

    # --------------------------------------------------------
    # ITEM NAME
    # --------------------------------------------------------

    if lost_name and found_name:

        if lost_name == found_name:

            score += 40

        elif (
            lost_name in found_name
            or
            found_name in lost_name
        ):

            score += 25

    # --------------------------------------------------------
    # CATEGORY
    # --------------------------------------------------------

    lost_category = (
        lost["item_category"] or ""
    ).strip().lower()

    found_category = (
        found["item_category"] or ""
    ).strip().lower()

    if (
        lost_category
        and
        found_category
        and
        lost_category == found_category
    ):

        score += 20

    # --------------------------------------------------------
    # LOCATION
    # --------------------------------------------------------

    lost_location = (
        lost["location"] or ""
    ).strip().lower()

    found_location = (
        found["location"] or ""
    ).strip().lower()

    if (
        lost_location
        and
        found_location
        and
        lost_location == found_location
    ):

        score += 25

    # --------------------------------------------------------
    # DESCRIPTION
    # --------------------------------------------------------

    lost_desc = (
        lost["description"] or ""
    ).lower()

    found_desc = (
        found["description"] or ""
    ).lower()

    common_words = (
        set(lost_desc.split())
        &
        set(found_desc.split())
    )

    if common_words:

        score += min(
            len(common_words) * 3,
            15
        )

    return min(score, 100)


def find_matches(report_id):

    conn = get_db()

    report = conn.execute("""
        SELECT *
        FROM reports
        WHERE id=?
    """, (
        report_id,
    )).fetchone()

    if not report:

        conn.close()
        return []

    if report["category"] not in [
        "lost",
        "found"
    ]:

        conn.close()
        return []

    opposite = (
        "found"
        if report["category"] == "lost"
        else "lost"
    )

    results = conn.execute("""
        SELECT *
        FROM reports

        WHERE category=?

        AND status != 'Resolved'

        AND id != ?
    """, (
        opposite,
        report_id
    )).fetchall()

    matches = []

    for item in results:

        score = calculate_match(
            report,
            item
        )

        if score >= 30:

            matches.append({
                "report": item,
                "score": score
            })

    conn.close()

    matches.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    return matches


# ============================================================
# BASE HTML
# ============================================================

BASE_HTML = """

<!DOCTYPE html>

<html lang="en">

<head>

<meta charset="UTF-8">

<meta
name="viewport"
content="width=device-width, initial-scale=1.0"
>

<title>MyCampus</title>

<link
rel="stylesheet"
href="https://unpkg.com/leaflet@1.9.4/dist/leaflet.css"
/>

<script
src="https://unpkg.com/leaflet@1.9.4/dist/leaflet.js">
</script>

<style>

/* ============================================================
   GLOBAL
   ============================================================ */

* {
    box-sizing: border-box;
}

html {
    scroll-behavior: smooth;
}

body {

    margin: 0;

    font-family:
    Arial,
    Helvetica,
    sans-serif;

    background: #f4f7fb;

    color: #1f2937;
}


/* ============================================================
   NAVBAR
   ============================================================ */

nav {

    background: #172554;

    padding: 12px 4%;

    display: flex;

    justify-content: space-between;

    align-items: center;

    gap: 15px;

    position: sticky;

    top: 0;

    z-index: 1000;

    box-shadow:
    0 4px 15px rgba(0,0,0,.18);
}


/* BRAND */

.logo {

    color: white;

    font-size: 22px;

    font-weight: 800;

    text-decoration: none;

    white-space: nowrap;

    display: flex;

    align-items: center;

    gap: 6px;
}


/* NAV LINKS */

.nav-links {

    display: flex;

    align-items: center;

    justify-content: flex-end;

    gap: 5px;

    flex-wrap: wrap;
}

.nav-links a {

    color: white;

    text-decoration: none;

    padding: 10px 12px;

    border-radius: 8px;

    font-size: 13px;

    font-weight: 700;

    transition:
    all .25s ease;

    white-space: nowrap;
}

.nav-links a:hover {

    background: #2563eb;

    transform:
    translateY(-2px);
}


/* LOGOUT */

.logout-link {

    background:
    #dc2626 !important;

    color: white !important;
}

.logout-link:hover {

    background:
    #b91c1c !important;
}


/* ACTIVE STYLE */

.nav-links a:active {

    transform:
    translateY(0);
}


/* ============================================================
   CONTAINER
   ============================================================ */

.container {

    width: 92%;

    max-width: 1200px;

    margin: 30px auto;

    min-height: 60vh;
}


/* ============================================================
   HERO
   ============================================================ */

.hero {

    background:
    linear-gradient(
        135deg,
        #172554,
        #2563eb
    );

    color: white;

    padding: 55px 25px;

    border-radius: 20px;

    text-align: center;

    margin-bottom: 25px;

    box-shadow:
    0 8px 25px rgba(37,99,235,.18);
}

.hero h1 {

    font-size: 42px;

    margin: 0 0 10px;
}

.hero p {

    font-size: 18px;

    line-height: 1.6;
}


/* ============================================================
   BUTTON
   ============================================================ */

.btn {

    display: inline-block;

    padding: 12px 18px;

    border: none;

    border-radius: 8px;

    text-decoration: none;

    cursor: pointer;

    font-size: 15px;

    margin: 5px;

    font-weight: 600;

    transition:
    all .2s ease;
}

.btn:hover {

    transform:
    translateY(-2px);
}

.blue {
    background: #2563eb;
    color: white;
}

.red {
    background: #dc2626;
    color: white;
}

.green {
    background: #16a34a;
    color: white;
}

.orange {
    background: #f59e0b;
    color: white;
}

.dark {
    background: #172554;
    color: white;
}

.gray {
    background: #64748b;
    color: white;
}


/* ============================================================
   CARDS
   ============================================================ */

.cards {

    display: grid;

    grid-template-columns:
    repeat(
        auto-fit,
        minmax(230px, 1fr)
    );

    gap: 20px;

    margin: 25px 0;
}

.card {

    background: white;

    padding: 25px;

    border-radius: 15px;

    box-shadow:
    0 4px 15px rgba(0,0,0,.08);

    margin-bottom: 20px;
}

.card h2,
.card h3 {

    margin-top: 0;
}


/* ============================================================
   FORM
   ============================================================ */

.form-box {

    background: white;

    max-width: 700px;

    margin: 30px auto;

    padding: 30px;

    border-radius: 15px;

    box-shadow:
    0 4px 15px rgba(0,0,0,.08);
}

input,
select,
textarea {

    width: 100%;

    padding: 12px;

    margin:
    6px 0 15px;

    border:
    1px solid #cbd5e1;

    border-radius: 7px;

    font-size: 15px;

    background: white;
}

input:focus,
select:focus,
textarea:focus {

    outline: none;

    border-color: #2563eb;

    box-shadow:
    0 0 0 3px rgba(37,99,235,.10);
}

textarea {

    height: 110px;

    resize: vertical;
}

label {

    font-weight: bold;

    display: block;
}


/* ============================================================
   DASHBOARD
   ============================================================ */

.stats {

    display: grid;

    grid-template-columns:
    repeat(
        auto-fit,
        minmax(160px,1fr)
    );

    gap: 15px;

    margin-bottom: 25px;
}

.stat {

    background: white;

    padding: 20px;

    border-radius: 12px;

    text-align: center;

    box-shadow:
    0 3px 12px rgba(0,0,0,.07);
}

.stat h2 {

    font-size: 30px;

    margin: 5px;
}


/* ============================================================
   REPORT
   ============================================================ */

.report-actions {

    display: flex;

    flex-wrap: wrap;

    gap: 8px;

    margin-top: 12px;
}

.danger-zone {

    background: #fff1f2;

    border:
    1px solid #fecdd3;

    padding: 15px;

    border-radius: 12px;

    margin: 20px 0;
}

.report {

    background: white;

    padding: 20px;

    margin: 15px 0;

    border-radius: 12px;

    box-shadow:
    0 3px 12px rgba(0,0,0,.07);
}

.badge {

    display: inline-block;

    background: #e2e8f0;

    padding: 5px 10px;

    border-radius: 20px;

    font-size: 13px;

    font-weight: bold;
}


/* ============================================================
   MAP
   ============================================================ */

#map {

    height: 620px;

    border-radius: 12px;

    margin-top: 15px;

    overflow: hidden;
}


/* ============================================================
   LOCATION MAP UI
   ============================================================ */

.location-map {
    width: 100%;
    height: 620px;
    border-radius: 14px;
    border: 1px solid #cbd5e1;
    overflow: hidden;
    box-shadow: 0 4px 14px rgba(0,0,0,.08);
    margin: 12px 0 15px;
}

.map-section {
    margin: 18px 0;
}

.map-section h3 {
    margin-bottom: 6px;
}

.muted {
    color: #64748b;
    line-height: 1.5;
}

.map-buttons {
    display: flex;
    gap: 10px;
    flex-wrap: wrap;
}

.admin-report-map {
    width: 100%;
    height: 650px;
    border-radius: 14px;
    border: 1px solid #cbd5e1;
    overflow: hidden;
    box-shadow: 0 4px 14px rgba(0,0,0,.08);
    margin: 12px 0 15px;
}

@media (max-width: 700px) {
    #map, .location-map {
        height: 480px;
    }
}


/* ============================================================
   SOS
   ============================================================ */

.sos {

    position: fixed;

    right: 20px;

    bottom: 20px;

    width: 70px;

    height: 70px;

    border-radius: 50%;

    background: #dc2626;

    color: white;

    border:
    5px solid white;

    box-shadow:
    0 5px 20px rgba(0,0,0,.3);

    font-weight: bold;

    cursor: pointer;

    z-index: 999;

    font-size: 16px;
}

.sos:hover {

    transform:
    scale(1.05);
}


/* ============================================================
   ALERT
   ============================================================ */

.alert {

    padding: 12px;

    margin-bottom: 15px;

    background: #dcfce7;

    color: #166534;

    border-radius: 8px;

    border:
    1px solid #bbf7d0;
}


/* ============================================================
   FOOTER
   ============================================================ */

footer {

    margin-top: 50px;

    padding: 30px 20px;

    text-align: center;

    background: #172554;

    color: white;

    line-height: 1.7;
}


/* ============================================================
   MOBILE NAVBAR
   ============================================================ */

@media(max-width:900px) {

    nav {

        align-items: flex-start;

        flex-direction: column;

        padding: 14px 4%;
    }

    .nav-links {

        width: 100%;

        justify-content: flex-start;
    }

}


@media(max-width:600px) {

    .hero h1 {

        font-size: 30px;
    }

    .hero {

        padding: 40px 18px;
    }

    .nav-links {

        display: grid;

        grid-template-columns:
        repeat(2, 1fr);

        width: 100%;

        gap: 6px;
    }

    .nav-links a {

        text-align: center;

        font-size: 12px;

        padding: 10px 5px;
    }

    .logout-link {

        grid-column:
        span 2;
    }

    .container {

        width: 94%;
    }

}

</style>

</head>


<body>


<!-- ==========================================================
     NAVBAR
     ========================================================== -->

<nav>

<a href="/" class="logo">

🛡️ MyCampus

</a>


<div class="nav-links">

{% if session.get("role") == "admin" %}
<a href="/admin/users">👥 USER MANAGEMENT</a>
{% endif %}

<!-- HOME -->

<a href="/">

🏠 HOME

</a>


{% if session.get("user_id") %}


<!-- DASHBOARD -->

<a href="/dashboard">

📊 DASHBOARD

</a>


<!-- MY REPORTS -->

<a href="/my-reports">

📋 MY REPORTS

</a>


<!-- HISTORY -->

<a href="/history">

📜 HISTORY

</a>


<!-- NOTIFICATIONS -->

<a href="/notifications">

🔔 NOTIFICATIONS

</a>


{% endif %}


<!-- ABOUT -->

<a href="/about">

ℹ️ ABOUT

</a>


{% if session.get("user_id") %}


<!-- LOGOUT -->

<a
href="/logout"
class="logout-link"
>

🚪 LOGOUT

</a>


{% endif %}


</div>

</nav>


<!-- ==========================================================
     MAIN CONTAINER
     ========================================================== -->

<div class="container">


{% with messages = get_flashed_messages() %}

{% for message in messages %}

<div class="alert">

{{ message }}

</div>

{% endfor %}

{% endwith %}


{{ content|safe }}


</div>


<!-- ==========================================================
     FOOTER
     ========================================================== -->

<footer>

🛡️ MyCampus

<br>

Smart Campus Safety & Assistance System

<br><br>

<strong>
Website Made by SOHAM GHOSH
</strong>

</footer>


</body>

</html>

"""


# ============================================================
# RENDER PAGE
# ============================================================

def render_page(content, **kwargs):

    return render_template_string(
        BASE_HTML,

        content=render_template_string(
            content,
            **kwargs
        )
    )


# ============================================================
# HOME
# ============================================================

@app.route("/")
def home():

    content = """

    <div class="hero">

        <h1>🛡️ MyCampus</h1>

        <p>
        Smart Campus Safety & Assistance System
        </p>

        <p>
        Emergency + Lost & Found + GPS + Smart Matching
        </p>


        {% if session.get("user_id") %}


        <a
        href="/report/emergency"
        class="btn red">

        🚨 Report Emergency

        </a>


        <a
        href="/report/lost"
        class="btn orange">

        🎒 Report Lost Item

        </a>


        <a
        href="/report/found"
        class="btn green">

        🔎 Report Found Item

        </a>


        {% else %}


        <a
        href="/login"
        class="btn blue">

        🔐 Login to Continue

        </a>


        {% endif %}

    </div>


    <div class="cards">


        <div class="card">

            <h2>
            🚨 Emergency
            </h2>

            <p>
            Quickly report fire, medical,
            accident and security emergencies.
            </p>

        </div>


        <div class="card">

            <h2>
            📍 GPS
            </h2>

            <p>
            Capture the location of an
            incident using GPS.
            </p>

        </div>


        <div class="card">

            <h2>
            🤖 Smart Matching
            </h2>

            <p>
            Automatically find possible
            Lost and Found matches.
            </p>

        </div>


        <div class="card">

            <h2>
            📊 Admin Dashboard
            </h2>

            <p>
            Admins can monitor
            and manage all reports.
            </p>

        </div>


        <div class="card">

            <h2>
            🔔 Notifications
            </h2>

            <p>
            Receive updates about
            reports and possible matches.
            </p>

        </div>


    </div>


    <button
    class="sos"
    onclick="sos()">

    SOS

    </button>


    <script>

    function sos() {

        if (!navigator.geolocation) {

            alert(
                "GPS is not supported."
            );

            window.location.href =
            "/report/emergency";

            return;
        }


        navigator.geolocation.getCurrentPosition(

            function(position) {

                let lat =
                position.coords.latitude;

                let lon =
                position.coords.longitude;


                window.location.href =
                "/report/emergency?lat="
                + lat
                + "&lon="
                + lon;

            },


            function() {

                window.location.href =
                "/report/emergency";

            }

        );

    }

    </script>

    """

    return render_page(content)


# ============================================================
# ABOUT
# ============================================================

@app.route("/about")
def about():

    content = """

    <div class="hero">

        <h1>
        🛡️ About MyCampus
        </h1>

        <p>
        Smart Campus Safety & Assistance System
        </p>

    </div>


    <div class="card">

        <h2>
        About the Website
        </h2>

        <p>

        MyCampus is a smart campus safety and
        assistance platform designed to help
        students and admins report
        emergencies, manage lost and found items,
        capture GPS locations, track report history,
        and receive notifications.

        </p>


        <h3>
        Key Features
        </h3>


        <ul>

            <li>
            🚨 Emergency reporting
            </li>

            <li>
            🎒 Lost & Found management
            </li>

            <li>
            📍 GPS location capture
            </li>

            <li>
            🤖 Smart Lost & Found matching
            </li>

            <li>
            📊 Admin dashboard
            </li>

            <li>
            🔔 Notifications
            </li>

            <li>
            📜 Report history
            </li>

        </ul>


        <div
        class="card"
        style="margin-top:20px;text-align:center;"
        >

            <h2>
            👨‍💻 Website Made by SOHAM GHOSH
            </h2>

            <p>
            Designed and developed as a Smart Campus
            Safety & Assistance System.
            </p>

        </div>


        <a
        href="/"
        class="btn blue">

        ← Back to Home

        </a>

    </div>

    """

    return render_page(content)


# ============================================================
# LOGIN SELECTION
# ============================================================

@app.route("/login")
def login():

    content = """

    <div class="form-box">

        <h2>
        🔐 Login
        </h2>

        <p>
        Select your account type to continue.
        </p>


        <div class="cards">


            <div
            class="card"
            style="text-align:center;"
            >

                <h2>
                🎓 Student Login
                </h2>

                <p>
                Login using Admission Number
                + Password.
                </p>


                <a
                href="/student-login"
                class="btn blue"
                >

                Student Login

                </a>

            </div>


            <div
            class="card"
            style="text-align:center;"
            >

                <h2>
                👨‍💼 Admin Login
                </h2>

                <p>
                Login using Admin ID
                + Password.
                </p>


                <a
                href="/admin-login"
                class="btn dark"
                >

                Admin Login

                </a>

            </div>


        </div>

    </div>

    """

    return render_page(content)


# ============================================================
# STUDENT LOGIN
# ============================================================

@app.route(
    "/student-login",
    methods=["GET", "POST"]
)
def student_login():

    if request.method == "POST":

        admission_number = request.form.get(
            "admission_number",
            ""
        ).strip().upper()

        password = request.form.get(
            "password",
            ""
        )


        conn = get_db()

        user = conn.execute("""
            SELECT *
            FROM users

            WHERE LOWER(admission_number)=LOWER(?)

            AND role='student'
        """, (
            admission_number,
        )).fetchone()

        conn.close()


        if (
            user
            and
            check_password_hash(
                user["password"],
                password
            )
        ):

            session.clear()

            session["user_id"] = user["id"]

            session["name"] = user["name"]

            session["role"] = "student"

            session["admission_number"] = (
                user["admission_number"]
            )


            flash(
                "Student login successful."
            )


            return redirect(
                url_for("dashboard")
            )


        flash(
            "Invalid Admission Number or Password."
        )


        return redirect(
            url_for("student_login")
        )


    content = """

    <div class="form-box">

        <h2>
        🎓 Student Login
        </h2>

        <p>
        Login using your Admission Number and Password.
        </p>


        <form method="POST">


            <label>
            Admission Number
            </label>


            <input
            type="text"
            name="admission_number"
            placeholder="Enter Admission Number"
            required
            autocomplete="username"
            >


            <label>
            Password
            </label>


            <input
            type="password"
            name="password"
            placeholder="Enter Password"
            required
            autocomplete="current-password"
            >


            <button
            type="submit"
            class="btn blue"
            >

            🎓 Student Login

            </button>


        </form>


        <div
        class="card"
        style="margin-top:20px;"
        >

            <h3>
            Demo Student
            </h3>

            <p>
            Admission Number:
            <b>student</b>
            </p>

            <p>
            Password:
            <b>student123</b>
            </p>

        </div>


        <p>

            <a href="/forgot-password/student">

            🔑 Forgot Password?

            </a>

        </p>


        <p>

            <a href="/login">

            ← Back to Login Options

            </a>

        </p>


    </div>

    """

    return render_page(content)


# ============================================================
# ADMIN LOGIN
# ============================================================

@app.route(
    "/admin-login",
    methods=["GET", "POST"]
)
def admin_login():

    if request.method == "POST":

        username = request.form.get(
            "username",
            ""
        ).strip().upper()

        password = request.form.get(
            "password",
            ""
        )


        conn = get_db()

        user = conn.execute("""
            SELECT *
            FROM users

            WHERE LOWER(username)=LOWER(?)

            AND role='admin'
        """, (
            username,
        )).fetchone()

        conn.close()


        if (
            user
            and
            check_password_hash(
                user["password"],
                password
            )
        ):

            session.clear()

            session["user_id"] = user["id"]

            session["name"] = user["name"]

            session["role"] = "admin"

            session["username"] = user["username"]


            flash(
                "Admin login successful."
            )


            return redirect(
                url_for("dashboard")
            )


        flash(
            "Invalid Admin ID or Password."
        )


        return redirect(
            url_for("admin_login")
        )


    content = """

    <div class="form-box">

        <h2>
        👨‍💼 Admin Login
        </h2>

        <p>
        Login using your Admin ID and Password.
        </p>


        <form method="POST">


            <label>
            Admin ID
            </label>


            <input
            type="text"
            name="username"
            placeholder="Enter Admin ID"
            required
            autocomplete="username"
            >


            <label>
            Password
            </label>


            <input
            type="password"
            name="password"
            placeholder="Enter Admin Password"
            required
            autocomplete="current-password"
            >


            <button
            type="submit"
            class="btn dark"
            >

            👨‍💼 Admin Login

            </button>


        </form>


        <p>

            <a href="/forgot-password/admin">

            🔑 Forgot Password?

            </a>

        </p>


        <div
        class="card"
        style="margin-top:20px;"
        >

            <h3>
            Demo Admin
            </h3>

            <p>
            Admin ID:
            <b>admin</b>
            </p>

            <p>
            Password:
            <b>admin123</b>
            </p>

        </div>


        <p>

            <a href="/login">

            ← Back to Login Options

            </a>

        </p>


    </div>

    """

    return render_page(content)


# ============================================================
# ADMIN — STUDENT & ADMIN DATA MANAGEMENT
# ============================================================

@app.route("/admin/users", methods=["GET", "POST"])
def admin_users():
    if session.get("role") != "admin":
        return redirect("/login")

    if request.method == "POST":
        entry_type = request.form.get("entry_type", "student").strip().lower()
        name = request.form.get("name", "").strip()
        admission_number = request.form.get("admission_number", "").strip().upper() or None
        username = request.form.get("username", "").strip().upper() or None
        date_of_birth = request.form.get("date_of_birth", "").strip() or None
        password = request.form.get("password", "")

        if not name or not date_of_birth or len(password) < 6:
            flash("Name, DOB and a password of at least 6 characters are required.")
            return redirect(url_for("admin_users"))

        if entry_type == "student":
            if not admission_number:
                flash("Student Admission Number is required.")
                return redirect(url_for("admin_users"))
            username = None
            role = "student"
            identifier = admission_number
            field = "admission_number"
        elif entry_type == "admin":
            if not username:
                flash("Admin ID is required.")
                return redirect(url_for("admin_users"))
            admission_number = None
            role = "admin"
            identifier = username
            field = "username"
        else:
            flash("Invalid account type.")
            return redirect(url_for("admin_users"))

        conn = get_db()
        try:
            existing = conn.execute(
                f"SELECT id FROM users WHERE LOWER({field})=LOWER(?) LIMIT 1",
                (identifier,)
            ).fetchone()
            if existing:
                flash(f"{identifier} already exists.")
                return redirect(url_for("admin_users"))

            conn.execute("""
                INSERT INTO users
                (name, admission_number, username, date_of_birth, password, role, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
            """, (
                name, admission_number, username, date_of_birth,
                generate_password_hash(password), role,
                datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            ))
            conn.commit()
            flash(f"{entry_type.title()} account created successfully.")
        except sqlite3.IntegrityError as e:
            conn.rollback()
            flash(f"Could not create account: {e}")
        finally:
            conn.close()
        return redirect(url_for("admin_users"))

    conn = get_db()
    students = conn.execute("""
        SELECT id,name,admission_number,date_of_birth,created_at
        FROM users WHERE role='student' ORDER BY id DESC
    """).fetchall()
    admins = conn.execute("""
        SELECT id,name,username,date_of_birth,created_at
        FROM users WHERE role='admin' ORDER BY id DESC
    """).fetchall()
    conn.close()

    content = """
    <div class="card">
        <h2>👑 Admin — User Management</h2>
        <p>Admin can add, edit, delete, reset passwords, and import Student/Admin accounts from Excel.</p>

        <div class="card">
            <h3>📥 Import from Excel</h3>
            <p>Use an <b>.xlsx</b> file. Recommended workbook sheets:</p>
            <ul>
                <li><b>Students</b>: Name, Admission Number, DOB, Password</li>
                <li><b>Admins</b>: Name, Admin ID, DOB, Password</li>
            </ul>
            <p>You can also use one sheet with an <b>Account Type</b> column containing Student/Admin.</p>
            <a href="/admin/users/excel-template" class="btn gray">📄 Download Excel Template</a>
            <form method="POST" action="/admin/users/import" enctype="multipart/form-data" style="margin-top:15px;">
                <input type="file" name="excel_file" accept=".xlsx" required>
                <button type="submit" class="btn green">📥 Import Excel</button>
            </form>
        </div>

        <div class="card">
            <h3>🎓 Students ({{ students|length }})</h3>
            {% for s in students %}
            <div class="report">
                <b>{{ s['admission_number'] }}</b> — {{ s['name'] }} — DOB: {{ s['date_of_birth'] }}
                <div class="report-actions">
                    <a class="btn blue" href="/admin/users/edit/{{ s['id'] }}">✏️ Edit</a>
                    <a class="btn orange" href="/admin/users/reset-password/{{ s['id'] }}">🔑 Reset Password</a>
                    <form method="POST" action="/admin/users/delete/{{ s['id'] }}" style="display:inline;" onsubmit="return confirm('Delete this student account? Reports and notifications will also be removed.');"><button class="btn red" type="submit">🗑️ Delete</button></form>
                </div>
            </div>
            {% else %}<p>No students found.</p>{% endfor %}
        </div>

        <div class="card">
            <h3>👨‍💼 Admins ({{ admins|length }})</h3>
            {% for a in admins %}
            <div class="report">
                <b>{{ a['username'] }}</b> — {{ a['name'] }} — DOB: {{ a['date_of_birth'] }}
                <div class="report-actions">
                    <a class="btn blue" href="/admin/users/edit/{{ a['id'] }}">✏️ Edit</a>
                    <a class="btn orange" href="/admin/users/reset-password/{{ a['id'] }}">🔑 Reset Password</a>
                    {% if a['id'] != session.get('user_id') %}
                    <form method="POST" action="/admin/users/delete/{{ a['id'] }}" style="display:inline;" onsubmit="return confirm('Delete this admin account?');"><button class="btn red" type="submit">🗑️ Delete</button></form>
                    {% else %}<span class="badge">Current Admin</span>{% endif %}
                </div>
            </div>
            {% else %}<p>No admins found.</p>{% endfor %}
        </div>

        <a href="/dashboard" class="btn gray">← Dashboard</a>
    </div>
    """
    return render_page(content, students=students, admins=admins)


def _excel_value(value):
    if value is None:
        return ""
    if hasattr(value, "strftime"):
        return value.strftime("%Y-%m-%d")
    return str(value).strip()


def _header_map(headers):
    return {str(h).strip().lower().replace("_", " "): i for i, h in enumerate(headers) if h is not None}


def _get_cell(row, mapping, *names):
    for name in names:
        idx = mapping.get(name.lower())
        if idx is not None and idx < len(row):
            return _excel_value(row[idx])
    return ""


def import_users_from_workbook(workbook):
    imported = 0
    skipped = 0
    errors = []
    conn = get_db()

    def process_rows(rows, forced_role=None):
        nonlocal imported, skipped
        rows = list(rows)
        if not rows:
            return
        headers = list(rows[0])
        mapping = _header_map(headers)
        for excel_row_number, row in enumerate(rows[1:], start=2):
            role_value = _get_cell(row, mapping, "account type", "type", "role").lower()
            role = forced_role or ("admin" if role_value == "admin" else "student")
            name = _get_cell(row, mapping, "name", "full name")
            admission = _get_cell(row, mapping, "admission number", "admission no", "admission")
            username = _get_cell(row, mapping, "admin id", "admin id number", "username", "user name")
            dob = _get_cell(row, mapping, "dob", "date of birth", "date")
            password = _get_cell(row, mapping, "password", "pass")

            if role == "student":
                admission = admission.upper()
                if not name or not admission or not dob or len(password) < 6:
                    skipped += 1
                    errors.append(f"{workbook.sheetnames[0]} row {excel_row_number}: Student requires Name, Admission Number, DOB and Password (6+ chars).")
                    continue
                exists = conn.execute("SELECT id FROM users WHERE LOWER(admission_number)=LOWER(?)", (admission,)).fetchone()
                if exists:
                    skipped += 1
                    errors.append(f"Row {excel_row_number}: Student {admission} already exists.")
                    continue
                username = None
            else:
                username = username.upper()
                if not name or not username or not dob or len(password) < 6:
                    skipped += 1
                    errors.append(f"Row {excel_row_number}: Admin requires Name, Admin ID, DOB and Password (6+ chars).")
                    continue
                exists = conn.execute("SELECT id FROM users WHERE LOWER(username)=LOWER(?)", (username,)).fetchone()
                if exists:
                    skipped += 1
                    errors.append(f"Row {excel_row_number}: Admin {username} already exists.")
                    continue
                admission = None

            try:
                conn.execute("""INSERT INTO users
                    (name, admission_number, username, date_of_birth, password, role, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)""", (
                    name, admission, username, dob, generate_password_hash(password), role,
                    datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                ))
                imported += 1
            except sqlite3.IntegrityError as e:
                skipped += 1
                errors.append(f"Row {excel_row_number}: {e}")

    for ws in workbook.worksheets:
        rows = list(ws.iter_rows(values_only=True))
        if len(rows) < 2:
            continue
        title = ws.title.strip().lower()
        forced = "student" if title in ("students", "student") else ("admin" if title in ("admins", "admin") else None)
        process_rows(rows, forced)

    conn.commit()
    conn.close()
    return imported, skipped, errors


@app.route("/admin/users/import", methods=["POST"])
def admin_import_users():
    if session.get("role") != "admin":
        return redirect("/login")

    file = request.files.get("excel_file")
    if not file or not file.filename:
        flash("Please select an Excel .xlsx file.")
        return redirect(url_for("admin_users"))
    if not file.filename.lower().endswith(".xlsx"):
        flash("Only .xlsx Excel files are supported.")
        return redirect(url_for("admin_users"))

    try:
        workbook = load_workbook(file, data_only=True)
        imported, skipped, errors = import_users_from_workbook(workbook)
        flash(f"Excel import complete: {imported} account(s) imported, {skipped} row(s) skipped.")
        for error in errors[:8]:
            flash(error)
        if len(errors) > 8:
            flash(f"And {len(errors)-8} more row error(s) were skipped.")
    except Exception as e:
        flash(f"Excel import failed: {e}")
    return redirect(url_for("admin_users"))


@app.route("/admin/users/excel-template")
def admin_excel_template():
    if session.get("role") != "admin":
        return redirect("/login")
    from openpyxl import Workbook
    from io import BytesIO
    from flask import send_file
    wb = Workbook()
    ws = wb.active
    ws.title = "Students"
    ws.append(["Name", "Admission Number", "DOB", "Password"])
    ws.append(["Student 1", "2026BTCS001", "2007-01-01", "student123"])
    wa = wb.create_sheet("Admins")
    wa.append(["Name", "Admin ID", "DOB", "Password"])
    wa.append(["Admin 1", "ADMIN01", "1990-01-01", "admin123"])
    output = BytesIO()
    wb.save(output)
    output.seek(0)
    return send_file(output, as_attachment=True, download_name="MyCampus_User_Template.xlsx", mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@app.route("/admin/users/edit/<int:user_id>", methods=["GET", "POST"])
def admin_edit_user(user_id):
    if session.get("role") != "admin":
        return redirect("/login")
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        conn.close()
        flash("User not found.")
        return redirect(url_for("admin_users"))
    if request.method == "POST":
        name = request.form.get("name", "").strip()
        admission = request.form.get("admission_number", "").strip().upper() or None
        username = request.form.get("username", "").strip().upper() or None
        dob = request.form.get("date_of_birth", "").strip() or None
        if not name or not dob:
            conn.close(); flash("Name and DOB are required."); return redirect(url_for("admin_edit_user", user_id=user_id))
        try:
            if user["role"] == "student":
                if not admission:
                    raise ValueError("Admission Number is required.")
                duplicate = conn.execute("SELECT id FROM users WHERE LOWER(admission_number)=LOWER(?) AND id!=?", (admission,user_id)).fetchone()
                if duplicate: raise ValueError("Admission Number already exists.")
                username = None
            else:
                if not username:
                    raise ValueError("Admin ID is required.")
                duplicate = conn.execute("SELECT id FROM users WHERE LOWER(username)=LOWER(?) AND id!=?", (username,user_id)).fetchone()
                if duplicate: raise ValueError("Admin ID already exists.")
                admission = None
            conn.execute("UPDATE users SET name=?, admission_number=?, username=?, date_of_birth=? WHERE id=?", (name,admission,username,dob,user_id))
            conn.commit(); flash("User data updated successfully.")
            return redirect(url_for("admin_users"))
        except (sqlite3.IntegrityError, ValueError) as e:
            conn.rollback(); flash(str(e))
    conn.close()
    content = """
    <div class="form-box">
        <h2>✏️ Edit User</h2>
        <p>Account Type: <b>{{ user['role'].title() }}</b></p>
        <form method="POST">
            <label>Name</label><input name="name" value="{{ user['name'] }}" required>
            {% if user['role']=='student' %}
            <label>Admission Number</label><input name="admission_number" value="{{ user['admission_number'] }}" required>
            {% else %}
            <label>Admin ID</label><input name="username" value="{{ user['username'] }}" required>
            {% endif %}
            <label>Date of Birth</label><input type="date" name="date_of_birth" value="{{ user['date_of_birth'] }}" required>
            <button class="btn blue" type="submit">💾 Save Changes</button>
            <a class="btn gray" href="/admin/users">Cancel</a>
        </form>
    </div>
    """
    return render_page(content, user=user)


@app.route("/admin/users/reset-password/<int:user_id>", methods=["GET", "POST"])
def admin_reset_user_password(user_id):
    if session.get("role") != "admin":
        return redirect("/login")
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        conn.close(); flash("User not found."); return redirect(url_for("admin_users"))
    if request.method == "POST":
        password = request.form.get("password", "")
        confirm = request.form.get("confirm_password", "")
        if len(password) < 6 or password != confirm:
            conn.close(); flash("Passwords must match and contain at least 6 characters."); return redirect(url_for("admin_reset_user_password", user_id=user_id))
        conn.execute("UPDATE users SET password=? WHERE id=?", (generate_password_hash(password), user_id))
        conn.commit(); conn.close(); flash("Password reset successfully."); return redirect(url_for("admin_users"))
    conn.close()
    content = """
    <div class="form-box">
        <h2>🔑 Reset Password</h2>
        <p>User: <b>{{ user['name'] }}</b></p>
        <form method="POST">
            <label>New Password</label><input type="password" name="password" minlength="6" required>
            <label>Confirm Password</label><input type="password" name="confirm_password" minlength="6" required>
            <button class="btn orange" type="submit">🔑 Reset Password</button>
            <a class="btn gray" href="/admin/users">Cancel</a>
        </form>
    </div>
    """
    return render_page(content, user=user)


@app.route("/admin/users/delete/<int:user_id>", methods=["POST"])
def admin_delete_user(user_id):
    if session.get("role") != "admin":
        return redirect("/login")
    if user_id == session.get("user_id"):
        flash("You cannot delete the currently logged-in admin account.")
        return redirect(url_for("admin_users"))
    conn = get_db()
    user = conn.execute("SELECT name, role FROM users WHERE id=?", (user_id,)).fetchone()
    if not user:
        conn.close(); flash("User not found."); return redirect(url_for("admin_users"))
    conn.execute("DELETE FROM users WHERE id=?", (user_id,))
    conn.commit(); conn.close()
    flash(f"{user['role'].title()} account '{user['name']}' deleted successfully.")
    return redirect(url_for("admin_users"))


# ============================================================
# FORGOT PASSWORD
# ============================================================

@app.route(
    "/forgot-password/<user_type>",
    methods=["GET", "POST"]
)
def forgot_password(user_type):

    if user_type not in [
        "student",
        "admin"
    ]:

        return "Invalid user type", 400


    if request.method == "POST":

        admission_number = request.form.get(
            "admission_number",
            ""
        ).strip().lower()

        username = request.form.get(
            "username",
            ""
        ).strip().lower()

        new_password = request.form.get(
            "new_password",
            ""
        )

        confirm_password = request.form.get(
            "confirm_password",
            ""
        )


        if new_password != confirm_password:

            flash(
                "New password and confirm password do not match."
            )

            return redirect(
                url_for(
                    "forgot_password",
                    user_type=user_type
                )
            )


        if len(new_password) < 6:

            flash(
                "Password must be at least 6 characters."
            )

            return redirect(
                url_for(
                    "forgot_password",
                    user_type=user_type
                )
            )


        conn = get_db()


        if user_type == "student":

            user = conn.execute("""
                SELECT *
                FROM users

                WHERE admission_number=?

                AND role='student'
            """, (
                admission_number,
            )).fetchone()

        elif user_type == "admin":

            user = conn.execute("""
                SELECT * FROM users
                WHERE username=? AND role='admin'
            """, (username,)).fetchone()



        if not user:

            conn.close()

            flash(
                "Account details are incorrect."
            )

            return redirect(
                url_for(
                    "forgot_password",
                    user_type=user_type
                )
            )


        conn.execute("""
            UPDATE users

            SET password=?

            WHERE id=?
        """, (
            generate_password_hash(
                new_password
            ),
            user["id"]
        ))


        conn.commit()
        conn.close()


        flash(
            "Password changed successfully."
        )


        if user_type == "student":

            return redirect(
                url_for("student_login")
            )

        return redirect(
            url_for("admin_login")
        )


    if user_type == "student":

        title = "🎓 Student Forgot Password"

        form_fields = """

        <label>
        Admission Number
        </label>

        <input
        type="text"
        name="admission_number"
        placeholder="Enter Admission Number"
        required
        >

        """

    elif user_type == "admin":

        title = "👨‍💼 Admin Forgot Password"

        form_fields = """

        <label>
        Admin ID
        </label>

        <input
        type="text"
        name="username"
        placeholder="Enter Admin ID"
        required
        >

        """


    content = """

    <div class="form-box">

        <h2>
        {{ title }}
        </h2>


        <form method="POST">


            {{ form_fields|safe }}


            <label>
            New Password
            </label>


            <input
            type="password"
            name="new_password"
            minlength="6"
            required
            >


            <label>
            Confirm New Password
            </label>


            <input
            type="password"
            name="confirm_password"
            minlength="6"
            required
            >


            <button
            type="submit"
            class="btn blue"
            >

            🔐 Reset Password

            </button>


        </form>


        <p>

            <a href="/login">

            ← Back to Login

            </a>

        </p>


    </div>

    """


    return render_page(
        content,
        title=title,
        form_fields=form_fields
    )


# ============================================================
# LOGOUT
# ============================================================

@app.route("/logout")
def logout():

    session.clear()

    flash(
        "Logged out successfully."
    )

    return redirect("/")


# ============================================================
# REPORT
# ============================================================

@app.route(
    "/report/<category>",
    methods=["GET", "POST"]
)
def report(category):

    if not login_required():

        return redirect("/login")


    if category not in [
        "emergency",
        "lost",
        "found"
    ]:

        return "Invalid report type", 400


    # ========================================================
    # POST
    # ========================================================

    if request.method == "POST":

        report_type = request.form.get(
            "report_type",
            ""
        ).strip()


        name = request.form.get(
            "name",
            ""
        ).strip()


        item_name = request.form.get(
            "item_name",
            ""
        ).strip()


        item_category = request.form.get(
            "item_category",
            ""
        ).strip()


        location = request.form.get(
            "location",
            ""
        ).strip()


        latitude = request.form.get(
            "latitude",
            ""
        ).strip()


        longitude = request.form.get(
            "longitude",
            ""
        ).strip()


        description = request.form.get(
            "description",
            ""
        ).strip()


        priority = request.form.get(
            "priority",
            "Medium"
        ).strip()


        # ----------------------------------------------------
        # Validation
        # ----------------------------------------------------

        if not name:

            flash(
                "Please enter your name."
            )

            return redirect(
                url_for(
                    "report",
                    category=category
                )
            )


        if not location:

            flash(
                "Please enter the location."
            )

            return redirect(
                url_for(
                    "report",
                    category=category
                )
            )


        if not description:

            flash(
                "Please enter a description."
            )

            return redirect(
                url_for(
                    "report",
                    category=category
                )
            )


        # ----------------------------------------------------
        # GPS conversion
        # ----------------------------------------------------

        try:

            latitude_value = (
                float(latitude)
                if latitude
                else None
            )

        except ValueError:

            latitude_value = None


        try:

            longitude_value = (
                float(longitude)
                if longitude
                else None
            )

        except ValueError:

            longitude_value = None


        # ----------------------------------------------------
        # REPORT INSERT
        # ----------------------------------------------------

        conn = get_db()

        cur = conn.cursor()


        cur.execute("""
            INSERT INTO reports
            (
                user_id,
                category,
                report_type,
                name,
                item_name,
                item_category,
                location,
                latitude,
                longitude,
                description,
                image,
                priority,
                status,
                created_at
            )

            VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)
        """, (

            session["user_id"],

            category,

            report_type,

            name,

            item_name,

            item_category,

            location,

            latitude_value,

            longitude_value,

            description,

            None,

            priority,

            "Active",

            datetime.now().strftime(
                "%Y-%m-%d %H:%M:%S"
            )

        ))


        report_id = cur.lastrowid


        conn.commit()
        conn.close()


        # ----------------------------------------------------
        # HISTORY
        # ----------------------------------------------------

        add_history(
            report_id,
            "Report created"
        )


        # ----------------------------------------------------
        # NOTIFY ALL ADMINS
        # ----------------------------------------------------

        conn = get_db()


        admins = conn.execute("""
            SELECT id
            FROM users
            WHERE role='admin'
        """).fetchall()


        conn.close()


        for admin in admins:

            add_notification(
                admin["id"],
                f"New {category} report #{report_id}"
            )


        flash(
            "Report submitted successfully."
        )


        return redirect(
            f"/report/{category}/{report_id}"
        )


    # ========================================================
    # GET
    # ========================================================

    default_lat = request.args.get(
        "lat",
        ""
    )


    default_lon = request.args.get(
        "lon",
        ""
    )


    if category == "emergency":

        title = "🚨 Report Emergency"


        types = """

        <option>
        Fire
        </option>

        <option>
        Medical Emergency
        </option>

        <option>
        Accident
        </option>

        <option>
        Security Issue
        </option>

        <option>
        Other
        </option>

        """


        item_fields = ""


    elif category == "lost":

        title = "🎒 Report Lost Item"


        types = """

        <option>
        Lost Item
        </option>

        """


        item_fields = """

        <label>
        Item Name
        </label>

        <input
        type="text"
        name="item_name"
        placeholder="Example: Black Wallet"
        required
        >


        <label>
        Item Category
        </label>


        <select name="item_category">

            <option>
            Mobile
            </option>

            <option>
            Wallet
            </option>

            <option>
            ID Card
            </option>

            <option>
            Bag
            </option>

            <option>
            Book
            </option>

            <option>
            Other
            </option>

        </select>

        """


    else:

        title = "🔎 Report Found Item"


        types = """

        <option>
        Found Item
        </option>

        """


        item_fields = """

        <label>
        Item Name
        </label>

        <input
        type="text"
        name="item_name"
        placeholder="Example: Black Wallet"
        required
        >


        <label>
        Item Category
        </label>


        <select name="item_category">

            <option>
            Mobile
            </option>

            <option>
            Wallet
            </option>

            <option>
            ID Card
            </option>

            <option>
            Bag
            </option>

            <option>
            Book
            </option>

            <option>
            Other
            </option>

        </select>

        """


    # ========================================================
    # FORM
    # ========================================================

    content = """

    <div class="form-box">

        <h2>
        {{ title }}
        </h2>


        <form method="POST">


            <label>
            Your Name
            </label>


            <input
            type="text"
            name="name"
            value="{{ session.get('name','') }}"
            required
            >


            <label>
            Report Type
            </label>


            <select name="report_type">

                {{ types|safe }}

            </select>


            {{ item_fields|safe }}


            {% if category == "emergency" %}


            <label>
            Priority
            </label>


            <select name="priority">

                <option>
                Critical
                </option>

                <option>
                High
                </option>

                <option selected>
                Medium
                </option>

                <option>
                Low
                </option>

            </select>


            {% endif %}


            <label>
            Location
            </label>


            <input
            type="text"
            id="location"
            name="location"
            placeholder="Example: Library"
            required
            >


            <p id="gpsStatus">

            📍 Detecting your device location...

            </p>


            <div class="map-section">

                <h3>🗺️ Select / View Location</h3>

                <p class="muted">
                🏫 <b>{{ college_name }}</b><br>
                {{ college_address }}<br>
                The map opens around the college. You can use Satellite view, detect your GPS, drag the marker, or click anywhere to select a location.
                </p>

                <div id="reportMap" class="location-map"></div>

                <div class="map-buttons">
                    <button type="button" class="btn" onclick="showCollegeLocation()">🏫 College Location</button>
                    <button type="button" class="btn" onclick="mapToCurrentLocation()">🎯 Center on Marker</button>
                    <button type="button" class="btn green" onclick="openCurrentGoogleMaps()">🌐 Open Detected Location in Google Maps</button>
                </div>

            </div>


            <input
            type="hidden"
            id="latitude"
            name="latitude"
            value="{{ default_lat }}"
            >


            <input
            type="hidden"
            id="longitude"
            name="longitude"
            value="{{ default_lon }}"
            >


            <label>
            Description
            </label>


            <textarea
            name="description"
            placeholder="Describe the incident/item..."
            required
            ></textarea>


            <button
            class="btn red"
            type="submit"
            >

            Submit Report

            </button>


        </form>

    </div>


    <script>

    let reportMap = null;
    let reportMarker = null;
    let accuracyCircle = null;
    let currentLat = null;
    let currentLon = null;

    const osmLayer = L.tileLayer(
        'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
        {
            maxZoom: 20,
            attribution: '&copy; OpenStreetMap contributors'
        }
    );

    // Satellite imagery layer. This is real aerial/satellite imagery.
    // Google satellite tiles should NOT be called directly as raw tile URLs;
    // Google Maps JavaScript API requires an API key.
    const satelliteLayer = L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        {
            maxZoom: 20,
            attribution: 'Tiles &copy; Esri'
        }
    );

    function setMapLocation(lat, lon, accuracy) {

        currentLat = Number(lat);
        currentLon = Number(lon);

        document.getElementById('latitude').value = currentLat;
        document.getElementById('longitude').value = currentLon;

        const locationInput = document.getElementById('location');
        const googleUrl = 'https://www.google.com/maps/search/?api=1&query='
            + encodeURIComponent(currentLat.toFixed(7) + ',' + currentLon.toFixed(7));

        // GPS/map-selected location is stored with exact coordinates and
        // a Google Maps URL so the admin can open the same point later.
        if (!locationInput.value || locationInput.value.match(/^[-0-9.]+\\s*,\\s*[-0-9.]+$/) || locationInput.dataset.autoGps === '1') {
            locationInput.value = 'GPS: ' + currentLat.toFixed(7) + ', ' + currentLon.toFixed(7) + ' | Google Maps: ' + googleUrl;
            locationInput.dataset.autoGps = '1';
        }

        if (reportMarker) reportMap.removeLayer(reportMarker);
        if (accuracyCircle) reportMap.removeLayer(accuracyCircle);

        reportMarker = L.marker([currentLat, currentLon], {draggable: true})
            .addTo(reportMap)
            .bindPopup('<b>📍 Report Location</b><br>Lat: ' + currentLat.toFixed(6) + '<br>Lon: ' + currentLon.toFixed(6))
            .openPopup();

        reportMarker.on('dragend', function(e) {
            const pos = e.target.getLatLng();
            setMapLocation(pos.lat, pos.lng, null);
            document.getElementById('gpsStatus').innerHTML = '✅ Location updated by dragging the marker.';
        });

        if (accuracy && Number(accuracy) > 0) {
            accuracyCircle = L.circle([currentLat, currentLon], {radius: Number(accuracy)})
                .addTo(reportMap);
        }

        reportMap.setView([currentLat, currentLon], 18);
    }

    function mapClicked(e) {
        setMapLocation(e.latlng.lat, e.latlng.lng, null);
        document.getElementById('gpsStatus').innerHTML = '✅ Location selected from map.';
    }

    function showCollegeLocation() {
        currentLat = Number({{ college_fallback_lat }});
        currentLon = Number({{ college_fallback_lon }});

        reportMap.setView([currentLat, currentLon], {{ college_fallback_zoom }});

        if (reportMarker) {
            reportMap.removeLayer(reportMarker);
            reportMarker = null;
        }
        if (accuracyCircle) {
            reportMap.removeLayer(accuracyCircle);
            accuracyCircle = null;
        }

        reportMarker = L.marker([currentLat, currentLon], {draggable: true})
            .addTo(reportMap)
            .bindPopup('<b>🏫 {{ college_name }}</b><br>{{ college_address }}<br><br>Drag this marker or click the map to select the actual report location.')
            .openPopup();

        document.getElementById('gpsStatus').innerHTML = '🏫 College area loaded. Select the exact location on the map if needed.';

        reportMarker.on('dragend', function(e) {
            const pos = e.target.getLatLng();
            setMapLocation(pos.lat, pos.lng, null);
            document.getElementById('gpsStatus').innerHTML = '✅ Location updated by dragging the marker.';
        });
    }

    function openCurrentGoogleMaps() {
        if (currentLat === null || currentLon === null) {
            alert('First click "Detect My Location" or select a location on the map.');
            return;
        }
        const url = 'https://www.google.com/maps/search/?api=1&query='
            + encodeURIComponent(currentLat.toFixed(7) + ',' + currentLon.toFixed(7));
        window.open(url, '_blank', 'noopener');
    }

    function detectDeviceLocation() {

        const status = document.getElementById('gpsStatus');

        if (!navigator.geolocation) {
            status.innerHTML = '❌ This browser does not support device location. Please select the location on the map.';
            return;
        }

        status.innerHTML = '📍 Detecting your device location... Please allow location permission.';

        navigator.geolocation.getCurrentPosition(
            function(position) {
                setMapLocation(
                    position.coords.latitude,
                    position.coords.longitude,
                    position.coords.accuracy
                );
                status.innerHTML = '✅ Device location detected. Exact GPS saved and Google Maps link created.';
            },
            function(error) {
                let msg = '❌ Unable to detect device location. ';
                if (error.code === 1) msg += 'Please allow location permission in your browser.';
                else if (error.code === 2) msg += 'Location information is unavailable. Check GPS/Wi-Fi.';
                else if (error.code === 3) msg += 'Location request timed out. Try again.';
                else msg += 'Please click the map to select the location.';
                status.innerHTML = msg;
            },
            {enableHighAccuracy: true, timeout: 15000, maximumAge: 0}
        );
    }

    function mapToCurrentLocation() {
        if (currentLat !== null && currentLon !== null) {
            reportMap.setView([currentLat, currentLon], 18);
            if (reportMarker) reportMarker.openPopup();
        } else {
            detectDeviceLocation();
        }
    }

    function getLocation() {
        detectDeviceLocation();
    }

    document.addEventListener('DOMContentLoaded', function() {
        const locationInput = document.getElementById('location');
        if (locationInput) {
            locationInput.addEventListener('input', function() {
                this.dataset.autoGps = '0';
            });
        }

        const initialLat = {{ default_lat if default_lat else college_fallback_lat }};
        const initialLon = {{ default_lon if default_lon else college_fallback_lon }};
        const initialZoom = {{ 18 if default_lat and default_lon else college_fallback_zoom }};

        reportMap = L.map('reportMap', {
            zoomControl: true,
            preferCanvas: true,
            scrollWheelZoom: true
        }).setView([initialLat, initialLon], initialZoom);

        // IMPORTANT: Satellite is now the default view.
        satelliteLayer.addTo(reportMap);

        L.control.layers(
            {
                '🛰️ Satellite': satelliteLayer,
                '🗺️ Street / Buildings': osmLayer
            },
            null,
            {collapsed: false, position: 'topright'}
        ).addTo(reportMap);

        reportMap.on('click', mapClicked);

        {% if default_lat and default_lon %}
        setMapLocation({{ default_lat }}, {{ default_lon }}, null);
        document.getElementById('gpsStatus').innerHTML = '✅ SOS location loaded on the satellite map.';
        {% else %}
        showCollegeLocation();
        // Do not force a browser permission popup on page load.
        // The user can press "Detect My Location" when needed.
        {% endif %}

        setTimeout(function() { reportMap.invalidateSize(); }, 300);
    });


    {% if default_lat and default_lon %}


    document.getElementById(
        "gpsStatus"
    ).innerHTML =
    "✅ SOS GPS Location Captured";


    {% endif %}


    </script>

    """


    return render_page(
        content,

        title=title,

        types=types,

        item_fields=item_fields,

        category=category,

        default_lat=default_lat,

        default_lon=default_lon,

        college_name=COLLEGE_NAME,

        college_address=COLLEGE_ADDRESS,

        college_google_maps_url=COLLEGE_GOOGLE_MAPS_URL,

        college_fallback_lat=COLLEGE_FALLBACK_LAT,

        college_fallback_lon=COLLEGE_FALLBACK_LON,

        college_fallback_zoom=COLLEGE_FALLBACK_ZOOM
    )


# ============================================================
# REPORT DETAILS
# ============================================================

@app.route(
    "/report/<category>/<int:report_id>"
)
def report_details(
    category,
    report_id
):

    if not login_required():

        return redirect("/login")


    conn = get_db()


    report = conn.execute("""
        SELECT
            reports.*,
            users.email

        FROM reports

        LEFT JOIN users
        ON reports.user_id=users.id

        WHERE reports.id=?
    """, (
        report_id,
    )).fetchone()


    conn.close()


    if not report:

        flash(
            "Report not found."
        )

        return redirect("/dashboard")


    # --------------------------------------------------------
    # Access control
    # --------------------------------------------------------

    if (
        session.get("role") != "admin"
        and
        report["user_id"] != session.get("user_id")
    ):

        flash(
            "You are not allowed to view this report."
        )

        return redirect("/dashboard")


    matches = find_matches(
        report_id
    )


    content = """

    <div class="card">

        <h2>


        {% if report['category']=="emergency" %}

        🚨 Emergency Report


        {% elif report['category']=="lost" %}

        🎒 Lost Item


        {% else %}

        🔎 Found Item


        {% endif %}


        </h2>


        <p>
        <b>Report ID:</b>
        #{{ report['id'] }}
        </p>


        <p>
        <b>Name:</b>
        {{ report['name'] }}
        </p>


        <p>
        <b>Type:</b>
        {{ report['report_type'] }}
        </p>


        {% if report['item_name'] %}


        <p>
        <b>Item:</b>
        {{ report['item_name'] }}
        </p>


        {% endif %}


        {% if report['item_category'] %}


        <p>
        <b>Item Category:</b>
        {{ report['item_category'] }}
        </p>


        {% endif %}


        <p>
        <b>Location:</b>
        {{ report['location'] }}
        </p>


        <p>
        <b>Description:</b>
        {{ report['description'] }}
        </p>


        <p>
        <b>Priority:</b>
        {{ report['priority'] }}
        </p>


        <p>

        <b>Status:</b>

        <span class="badge">

        {{ report['status'] }}

        </span>

        </p>


        <p>
        <b>Created:</b>
        {{ report['created_at'] }}
        </p>


        {% if report['latitude']
        and report['longitude'] %}


        <div class="map-section">
            <h3>🗺️ Full Report Location Map</h3>
            <p class="muted">The marker shows the exact saved GPS location. Use Satellite for an aerial view or open the exact point in Google Maps.</p>
            <div class="map-buttons">
                <a class="btn green" target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query={{ report['latitude'] }},{{ report['longitude'] }}">🌐 Open Exact Location in Google Maps</a>
            </div>
            <div id="map"></div>
        </div>

        <script>

        const reportViewMap = L.map('map', {zoomControl: true})
            .setView([{{ report['latitude'] }}, {{ report['longitude'] }}], 18);

        const reportStreet = L.tileLayer(
            'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
            {maxZoom: 20, attribution: '&copy; OpenStreetMap contributors'}
        ).addTo(reportViewMap);

        const reportSatellite = L.tileLayer(
            'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
            {maxZoom: 20, attribution: 'Tiles &copy; Esri'}
        );

        L.control.layers(
            {'🗺️ Street / Buildings': reportStreet, '🛰️ Satellite': reportSatellite},
            null,
            {collapsed: false}
        ).addTo(reportViewMap);

        L.marker([{{ report['latitude'] }}, {{ report['longitude'] }}])
            .addTo(reportViewMap)
            .bindPopup('<b>📍 MyCampus Report #{{ report['id'] }}</b><br>{{ report['location']|e }}')
            .openPopup();

        L.circle([{{ report['latitude'] }}, {{ report['longitude'] }}], {radius: 25})
            .addTo(reportViewMap);

        setTimeout(function() { reportViewMap.invalidateSize(); }, 300);

        </script>


        {% endif %}


        <div class="report-actions">


            <a
            href="/history/{{ report['id'] }}"
            class="btn gray"
            >

            📜 View History

            </a>


            <a
            href="/dashboard"
            class="btn blue"
            >

            ← Dashboard

            </a>


        </div>


    </div>


    {% if matches %}


    <div class="card">

        <h2>
        🤖 Possible Matches
        </h2>


        <p>

        Our smart matching system found
        possible matching reports.

        </p>


        {% for match in matches %}


        <div class="report">


            <h3>

            Match Score:
            {{ match['score'] }}%

            </h3>


            <p>
            <b>Item:</b>
            {{ match['report']['item_name'] }}
            </p>


            <p>
            <b>Category:</b>
            {{ match['report']['item_category'] }}
            </p>


            <p>
            <b>Location:</b>
            {{ match['report']['location'] }}
            </p>


            <p>
            <b>Report ID:</b>
            #{{ match['report']['id'] }}
            </p>


            <a
            href="/report/{{ match['report']['category'] }}/{{ match['report']['id'] }}"
            class="btn blue"
            >

            View Match

            </a>


        </div>


        {% endfor %}


    </div>


    {% endif %}


    """


    return render_page(
        content,
        report=report,
        matches=matches
    )


# ============================================================
# MY REPORTS
# ============================================================

@app.route("/my-reports")
def my_reports():

    if not login_required():

        return redirect("/login")


    conn = get_db()


    reports = conn.execute("""
        SELECT *
        FROM reports

        WHERE user_id=?

        ORDER BY id DESC
    """, (
        session["user_id"],
    )).fetchall()


    conn.close()


    content = """

    <h2>
    📋 My Reports
    </h2>


    {% if reports %}


    <div class="danger-zone">

        <h3>
        🗑️ Delete Reports
        </h3>


        <p>
        Delete all of your reports and history.
        </p>


        <form
        method="POST"
        action="/delete-all-reports"
        onsubmit="return confirm(
        'Are you sure you want to permanently delete ALL your reports?'
        );"
        >


            <button
            type="submit"
            class="btn red"
            >

            🗑️ Delete All My Reports

            </button>


        </form>

    </div>


    {% endif %}


    {% if reports %}


        {% for r in reports %}


        <div class="report">


            <h3>


            {% if r['category']=="emergency" %}

            🚨 Emergency


            {% elif r['category']=="lost" %}

            🎒 Lost


            {% else %}

            🔎 Found


            {% endif %}


            #{{ r['id'] }}


            </h3>


            <p>
            <b>Location:</b>
            {{ r['location'] }}
            </p>


            <p>
            <b>Status:</b>
            {{ r['status'] }}
            </p>


            <div class="report-actions">


                <a
                href="/report/{{ r['category'] }}/{{ r['id'] }}"
                class="btn blue"
                >

                View Details

                </a>


                <a
                href="/history/{{ r['id'] }}"
                class="btn gray"
                >

                📜 History

                </a>


                <form
                method="POST"
                action="/delete-report/{{ r['id'] }}"
                style="display:inline;"
                onsubmit="return confirm(
                'Are you sure you want to delete this report?'
                );"
                >


                    <button
                    type="submit"
                    class="btn red"
                    >

                    🗑️ Delete

                    </button>


                </form>


            </div>


        </div>


        {% endfor %}


    {% else %}


        <div class="card">

            <h3>
            📭 No reports yet.
            </h3>

            <a
            href="/report/lost"
            class="btn orange"
            >

            🎒 Report Lost Item

            </a>

        </div>


    {% endif %}


    """


    return render_page(
        content,
        reports=reports
    )


# ============================================================
# DASHBOARD
# ============================================================

@app.route("/dashboard")
def dashboard():

    if not login_required():

        return redirect("/login")


    conn = get_db()


    if session.get("role") == "admin":


        reports = conn.execute("""
            SELECT
                reports.*,
                users.email

            FROM reports

            LEFT JOIN users
            ON reports.user_id=users.id

            ORDER BY reports.id DESC
        """).fetchall()


    else:


        reports = conn.execute("""
            SELECT *
            FROM reports

            WHERE user_id=?

            ORDER BY id DESC
        """, (
            session["user_id"],
        )).fetchall()


    conn.close()


    # ========================================================
    # STATS
    # ========================================================

    total = len(reports)


    emergency = sum(
        1 for r in reports
        if r["category"] == "emergency"
    )


    lost = sum(
        1 for r in reports
        if r["category"] == "lost"
    )


    found = sum(
        1 for r in reports
        if r["category"] == "found"
    )


    resolved = sum(
        1 for r in reports
        if r["status"] == "Resolved"
    )


    # ========================================================
    # FILTER
    # ========================================================

    search = request.args.get(
        "search",
        ""
    ).strip()


    category_filter = request.args.get(
        "category",
        ""
    )


    status_filter = request.args.get(
        "status",
        ""
    )


    if session.get("role") == "admin":


        filtered = []


        for r in reports:


            text = (
                str(r["name"] or "")
                + " "
                + str(r["item_name"] or "")
                + " "
                + str(r["location"] or "")
                + " "
                + str(r["description"] or "")
            ).lower()


            if (
                search
                and
                search.lower()
                not in text
            ):

                continue


            if (
                category_filter
                and
                r["category"]
                != category_filter
            ):

                continue


            if (
                status_filter
                and
                r["status"]
                != status_filter
            ):

                continue


            filtered.append(r)


        reports = filtered


    content = """

    <h2>


    {% if session.get("role") == "admin" %}

    👨‍💼 Admin Dashboard


    {% else %}

    👨‍🎓 Student Dashboard


    {% endif %}


    </h2>


    <div class="stats">


        <div class="stat">

            <h2>
            {{ total }}
            </h2>

            Total

        </div>


        <div class="stat">

            <h2>
            {{ emergency }}
            </h2>

            🚨 Emergency

        </div>


        <div class="stat">

            <h2>
            {{ lost }}
            </h2>

            🎒 Lost

        </div>


        <div class="stat">

            <h2>
            {{ found }}
            </h2>

            🔎 Found

        </div>


        <div class="stat">

            <h2>
            {{ resolved }}
            </h2>

            ✅ Resolved

        </div>


    </div>


    {% if session.get("role") == "admin" %}


    <div class="card">
        <h3>📍 Live Report Locations</h3>
        <p class="muted">All reports with GPS coordinates are shown here. Click a marker to open the exact location in Google Maps. This map is available only to admin users.</p>
        <div id="adminReportMap" class="admin-report-map"></div>
        <div class="map-buttons">
            <button type="button" class="btn blue" onclick="adminMapLocateMe()">📍 Center on My Location</button>
            <button type="button" class="btn" onclick="adminMapFitReports()">🗺️ Show All Reports</button>
        </div>
        <p id="adminMapStatus" class="muted">Loading report locations...</p>
    </div>

    <script>
    let adminReportMap = null;
    let adminReportMarkers = [];
    const adminOsmLayer = L.tileLayer(
        'https://{s}.tile.openstreetmap.org/{z}/{x}/{y}.png',
        {maxZoom: 20, attribution: '&copy; OpenStreetMap contributors'}
    );
    const adminSatelliteLayer = L.tileLayer(
        'https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}',
        {maxZoom: 20, attribution: 'Tiles &copy; Esri'}
    );

    function adminMapFitReports() {
        if (!adminReportMap || !adminReportMarkers.length) return;
        adminReportMap.fitBounds(L.featureGroup(adminReportMarkers).getBounds().pad(0.15));
    }

    function adminMapLocateMe() {
        if (!navigator.geolocation) {
            document.getElementById('adminMapStatus').innerHTML = '❌ Browser GPS is not supported.';
            return;
        }
        navigator.geolocation.getCurrentPosition(function(position) {
            adminReportMap.setView([position.coords.latitude, position.coords.longitude], 18);
            L.marker([position.coords.latitude, position.coords.longitude])
                .addTo(adminReportMap)
                .bindPopup('📍 Admin device current location')
                .openPopup();
        }, function() {
            document.getElementById('adminMapStatus').innerHTML = '❌ Could not detect admin device location. Please allow browser location permission.';
        }, {enableHighAccuracy: true, timeout: 15000, maximumAge: 0});
    }

    document.addEventListener('DOMContentLoaded', function() {
        const mapEl = document.getElementById('adminReportMap');
        if (!mapEl) return;

        adminReportMap = L.map('adminReportMap', {zoomControl: true, scrollWheelZoom: true})
            .setView([{{ college_fallback_lat }}, {{ college_fallback_lon }}], {{ college_fallback_zoom }});

        adminSatelliteLayer.addTo(adminReportMap);
        L.control.layers(
            {'🛰️ Satellite': adminSatelliteLayer, '🗺️ Street / Buildings': adminOsmLayer},
            null,
            {collapsed: false, position: 'topright'}
        ).addTo(adminReportMap);

        fetch('/api/reports', {headers: {'Accept': 'application/json'}})
            .then(function(response) {
                if (!response.ok) throw new Error('Unauthorized or server error');
                return response.json();
            })
            .then(function(reports) {
                adminReportMarkers = [];
                reports.forEach(function(r) {
                    const lat = Number(r.latitude);
                    const lon = Number(r.longitude);
                    if (!Number.isFinite(lat) || !Number.isFinite(lon)) return;

                    let icon = '📍';
                    if (r.category === 'emergency') icon = '🚨';
                    else if (r.category === 'lost') icon = '🎒';
                    else if (r.category === 'found') icon = '🔎';

                    const googleUrl = r.google_maps_url || ('https://www.google.com/maps/search/?api=1&query=' + encodeURIComponent(lat.toFixed(7) + ',' + lon.toFixed(7)));
                    const viewUrl = '/report/' + encodeURIComponent(r.category) + '/' + encodeURIComponent(r.id);
                    const popup = '<b>' + icon + ' Report #' + r.id + '</b><br>'
                        + 'Type: ' + (r.type || '') + '<br>'
                        + 'Location: ' + (r.location || 'GPS location') + '<br>'
                        + 'Priority: ' + (r.priority || '') + '<br>'
                        + 'Status: ' + (r.status || '') + '<br><br>'
                        + '<a href="' + googleUrl + '" target="_blank" rel="noopener">🌐 Open exact location in Google Maps</a><br>'
                        + '<a href="' + viewUrl + '">👁️ View full report</a>';

                    const marker = L.marker([lat, lon]).addTo(adminReportMap).bindPopup(popup);
                    adminReportMarkers.push(marker);
                });

                const status = document.getElementById('adminMapStatus');
                if (adminReportMarkers.length) {
                    status.innerHTML = '✅ ' + adminReportMarkers.length + ' report location(s) loaded. Only admin can access this map.';
                    adminMapFitReports();
                } else {
                    status.innerHTML = '📭 No GPS report locations have been submitted yet.';
                }
            })
            .catch(function(error) {
                document.getElementById('adminMapStatus').innerHTML = '❌ Could not load report locations: ' + error.message;
            });

        setTimeout(function() { adminReportMap.invalidateSize(); }, 400);
    });
    </script>

    <div class="card">

        <h3>
        🔍 Search & Filter
        </h3>


        <form method="GET">


            <input
            name="search"
            placeholder="Search item, location, description..."
            value="{{ search }}"
            >


            <select name="category">

                <option value="">
                All Categories
                </option>

                <option
                value="emergency"
                {% if category_filter=="emergency" %}
                selected
                {% endif %}
                >
                Emergency
                </option>

                <option
                value="lost"
                {% if category_filter=="lost" %}
                selected
                {% endif %}
                >
                Lost
                </option>

                <option
                value="found"
                {% if category_filter=="found" %}
                selected
                {% endif %}
                >
                Found
                </option>

            </select>


            <select name="status">

                <option value="">
                All Status
                </option>

                <option
                value="Active"
                {% if status_filter=="Active" %}
                selected
                {% endif %}
                >
                Active
                </option>

                <option
                value="In Progress"
                {% if status_filter=="In Progress" %}
                selected
                {% endif %}
                >
                In Progress
                </option>

                <option
                value="Resolved"
                {% if status_filter=="Resolved" %}
                selected
                {% endif %}
                >
                Resolved
                </option>

            </select>


            <button
            class="btn blue"
            >

            🔍 Search

            </button>


            <a
            href="/dashboard"
            class="btn gray"
            >

            Reset

            </a>


        </form>

    </div>


    {% endif %}


    <div class="danger-zone">


        {% if session.get("role") == "admin" %}


        <h3>
        🗑️ Report Management
        </h3>


        <p>
        Delete one report or delete all reports.
        </p>


        <form
        method="POST"
        action="/delete-all-reports"
        onsubmit="return confirm(
        'WARNING: This will delete ALL reports. Continue?'
        );"
        >


            <button
            type="submit"
            class="btn red"
            >

            🗑️ Delete All Reports

            </button>


        </form>

        {% else %}

        <h3>
        🗑️ My Report Management
        </h3>

        <p>
        You can delete your own reports.
        </p>

        <form
        method="POST"
        action="/delete-all-reports"
        onsubmit="return confirm(
        'Are you sure you want to delete ALL your reports?'
        );"
        >

            <button
            type="submit"
            class="btn red"
            >

            🗑️ Delete All My Reports

            </button>

        </form>

        {% endif %}

    </div>

    {% if reports %}

    {% for r in reports %}

    <div class="report">

        <h3>

        {% if r['category']=="emergency" %}

        🚨 Emergency

        {% elif r['category']=="lost" %}

        🎒 Lost Item

        {% else %}

        🔎 Found Item

        {% endif %}

        #{{ r['id'] }}

        </h3>

        <p>
        <b>Name:</b>
        {{ r['name'] }}
        </p>

        {% if r['item_name'] %}

        <p>
        <b>Item:</b>
        {{ r['item_name'] }}
        </p>

        {% endif %}

        <p>
        <b>Location:</b>
        📍 {{ r['location'] }}
        </p>

        <p>
        <b>Priority:</b>
        {{ r['priority'] }}
        </p>

        <p>
        <b>Status:</b>
        {{ r['status'] }}
        </p>

        {% if session.get("role") == "admin" %}

        <form
        method="POST"
        action="/update-status/{{ r['id'] }}"
        >

            <select name="status">

                <option
                {% if r['status']=="Active" %}
                selected
                {% endif %}
                >
                Active
                </option>

                <option
                {% if r['status']=="In Progress" %}
                selected
                {% endif %}
                >
                In Progress
                </option>

                <option
                {% if r['status']=="Resolved" %}
                selected
                {% endif %}
                >
                Resolved
                </option>

            </select>

            <button
            class="btn green"
            >

            Update Status

            </button>

        </form>

        {% endif %}

        <div class="report-actions">

            {% if r['latitude'] is not none and r['longitude'] is not none %}
            <a class="btn green" target="_blank" rel="noopener" href="https://www.google.com/maps/search/?api=1&query={{ r['latitude'] }},{{ r['longitude'] }}">🌐 Google Maps</a>
            {% endif %}

            <a
            href="/report/{{ r['category'] }}/{{ r['id'] }}"
            class="btn blue"
            >

            👁️ View

            </a>

            <a
            href="/history/{{ r['id'] }}"
            class="btn gray"
            >

            📜 History

            </a>

            <form
            method="POST"
            action="/delete-report/{{ r['id'] }}"
            style="display:inline;"
            onsubmit="return confirm(
            'Are you sure you want to delete this report?'
            );"
            >

                <button
                type="submit"
                class="btn red"
                >

                🗑️ Delete

                </button>

            </form>

        </div>

    </div>

    {% endfor %}

    {% else %}

    <div class="card">

        <h3>
        📭 No reports found.
        </h3>

    </div>

    {% endif %}

    """
    return render_page(
        content,

        reports=reports,

        total=total,

        emergency=emergency,

        lost=lost,

        found=found,

        resolved=resolved,

        search=search,

        category_filter=category_filter,

        status_filter=status_filter
    )

# ============================================================
# DELETE ONE REPORT
# ============================================================

@app.route(
    "/delete-report/<int:report_id>",
    methods=["POST"]
)
def delete_report(report_id):

    if not login_required():

        return redirect("/login")

    conn = get_db()

    report = conn.execute("""
        SELECT *
        FROM reports
        WHERE id=?
    """, (
        report_id,
    )).fetchone()

    if not report:

        conn.close()

        flash(
            "Report not found."
        )

        return redirect("/dashboard")

    # --------------------------------------------------------
    # Permission
    # --------------------------------------------------------

    if (
        session.get("role") != "admin"
        and
        report["user_id"] != session.get("user_id")
    ):

        conn.close()

        flash(
            "You are not allowed to delete this report."
        )

        return redirect("/dashboard")

    # --------------------------------------------------------
    # Delete report
    # --------------------------------------------------------

    conn.execute("""
        DELETE FROM history
        WHERE report_id=?
    """, (
        report_id,
    ))

    conn.execute("""
        DELETE FROM notifications
        WHERE message LIKE ?
    """, (
        f"%report #{report_id}%",
    ))

    conn.execute("""
        DELETE FROM reports
        WHERE id=?
    """, (
        report_id,
    ))

    conn.commit()
    conn.close()

    flash(
        f"Report #{report_id} deleted successfully."
    )

    return redirect("/dashboard")

# ============================================================
# DELETE ALL REPORTS
# ============================================================

@app.route(
    "/delete-all-reports",
    methods=["POST"]
)
def delete_all_reports():

    if not login_required():

        return redirect("/login")

    conn = get_db()

    if session.get("role") == "admin":

        reports = conn.execute("""
            SELECT id
            FROM reports
        """).fetchall()

    else:

        reports = conn.execute("""
            SELECT id
            FROM reports
            WHERE user_id=?
        """, (
            session.get("user_id"),
        )).fetchall()

    if not reports:

        conn.close()

        flash(
            "There are no reports to delete."
        )

        return redirect("/dashboard")

    report_ids = [
        r["id"]
        for r in reports
    ]

    # --------------------------------------------------------
    # Delete history
    # --------------------------------------------------------

    for report_id in report_ids:

        conn.execute("""
            DELETE FROM history
            WHERE report_id=?
        """, (
            report_id,
        ))

        conn.execute("""
            DELETE FROM notifications
            WHERE message LIKE ?
        """, (
            f"%report #{report_id}%",
        ))

    # --------------------------------------------------------
    # Delete reports
    # --------------------------------------------------------

    if session.get("role") == "admin":

        conn.execute(
            "DELETE FROM reports"
        )

        message = (
            f"{len(report_ids)} report(s) "
            "deleted successfully."
        )

    else:

        conn.execute("""
            DELETE FROM reports
            WHERE user_id=?
        """, (
            session.get("user_id"),
        ))

        message = (
            f"{len(report_ids)} of your "
            "report(s) deleted successfully."
        )

    conn.commit()
    conn.close()

    flash(message)

    return redirect("/dashboard")

# ============================================================
# UPDATE STATUS
# ============================================================

@app.route(
    "/update-status/<int:report_id>",
    methods=["POST"]
)
def update_status(report_id):

    if not admin_required():

        return redirect("/login")

    status = request.form.get(
        "status",
        ""
    ).strip()

    allowed_statuses = [
        "Active",
        "In Progress",
        "Resolved"
    ]

    if status not in allowed_statuses:

        flash(
            "Invalid status."
        )

        return redirect("/dashboard")

    conn = get_db()

    report = conn.execute("""
        SELECT *
        FROM reports
        WHERE id=?
    """, (
        report_id,
    )).fetchone()

    if not report:

        conn.close()

        flash(
            "Report not found."
        )

        return redirect("/dashboard")

    old_status = report["status"]

    conn.execute("""
        UPDATE reports

        SET status=?

        WHERE id=?
    """, (
        status,
        report_id
    ))

    conn.commit()
    conn.close()

    if old_status != status:

        add_history(
            report_id,
            "Status changed from "
            + str(old_status)
            + " to "
            + str(status)
        )

        if report["user_id"]:

            add_notification(
                report["user_id"],
                f"Your report #{report_id} "
                f"is now {status}."
            )

    flash(
        "Report status updated."
    )

    return redirect("/dashboard")

# ============================================================
# NOTIFICATIONS
# ============================================================

@app.route("/notifications")
def notifications():

    if not login_required():

        return redirect("/login")

    conn = get_db()

    notifications_data = conn.execute("""
        SELECT *
        FROM notifications

        WHERE user_id=?

        ORDER BY id DESC
    """, (
        session["user_id"],
    )).fetchall()

    conn.execute("""
        UPDATE notifications

        SET is_read=1

        WHERE user_id=?
    """, (
        session["user_id"],
    ))

    conn.commit()
    conn.close()

    content = """

    <div class="card">

        <h2>
        🔔 Notifications
        </h2>

        {% if notifications_data %}

            {% for n in notifications_data %}

            <div class="report">

                <p>
                {{ n['message'] }}
                </p>

                <small>
                {{ n['created_at'] }}
                </small>

            </div>

            {% endfor %}

        {% else %}

            <div class="report">

                <h3>
                📭 No notifications.
                </h3>

            </div>

        {% endif %}

    </div>

    """

    return render_page(
        content,
        notifications_data=notifications_data
    )

# ============================================================
# ALL HISTORY
# ============================================================

@app.route("/history")
def history_all():

    if not login_required():

        return redirect("/login")

    conn = get_db()

    if session.get("role") == "admin":

        history_data = conn.execute("""
            SELECT
                history.*,
                reports.category,
                reports.name,
                reports.user_id

            FROM history

            LEFT JOIN reports
            ON history.report_id = reports.id

            ORDER BY history.id DESC
        """).fetchall()

    else:

        history_data = conn.execute("""
            SELECT
                history.*,
                reports.category,
                reports.name,
                reports.user_id

            FROM history

            INNER JOIN reports
            ON history.report_id = reports.id

            WHERE reports.user_id=?

            ORDER BY history.id DESC
        """, (
            session.get("user_id"),
        )).fetchall()

    conn.close()

    content = """

    <div class="card">

        <h2>
        📜 History
        </h2>

        <p>
        All saved actions for your reports.
        </p>

        {% if history_data %}

            {% for h in history_data %}

            <div class="report">

                <h3>
                📋 Report #{{ h['report_id'] }}
                </h3>

                <p>
                <b>Action:</b>
                {{ h['action'] }}
                </p>

                {% if h['name'] %}

                <p>
                <b>Name:</b>
                {{ h['name'] }}
                </p>

                {% endif %}

                <small>
                {{ h['created_at'] }}
                </small>

                <div class="report-actions">

                    {% if h['category'] %}

                    <a
                    href="/report/{{ h['category'] }}/{{ h['report_id'] }}"
                    class="btn blue"
                    >

                    View Report

                    </a>

                    {% endif %}

                    <a
                    href="/history/{{ h['report_id'] }}"
                    class="btn gray"
                    >

                    View History

                    </a>

                </div>

            </div>

            {% endfor %}

        {% else %}

            <div class="report">

                <h3>
                📭 No history yet
                </h3>

            </div>

        {% endif %}

        <div class="danger-zone">

            <h3>
            🗑️ History Management
            </h3>

            <p>

            This clears history only.
            Reports will NOT be deleted.

            </p>

            <form
            method="POST"
            action="/clear-history"
            onsubmit="return confirm(
            'Clear all saved history?'
            );"
            >

                <button
                type="submit"
                class="btn red"
                >

                🗑️ Clear History

                </button>

            </form>

        </div>

    </div>

    """

    return render_page(
        content,
        history_data=history_data
    )

# ============================================================
# SINGLE REPORT HISTORY
# ============================================================

@app.route("/history/<int:report_id>")
def history(report_id):

    if not login_required():

        return redirect("/login")

    conn = get_db()

    report = conn.execute("""
        SELECT
            id,
            user_id,
            category,
            name

        FROM reports

        WHERE id=?
    """, (
        report_id,
    )).fetchone()

    if not report:

        conn.close()

        flash(
            "Report not found."
        )

        return redirect("/history")


    if (
        session.get("role") != "admin"
        and
        report["user_id"]
        !=
        session.get("user_id")
    ):

        conn.close()

        flash(
            "You are not allowed to view this history."
        )

        return redirect("/history")

    history_data = conn.execute("""
        SELECT *
        FROM history

        WHERE report_id=?

        ORDER BY id ASC
    """, (
        report_id,
    )).fetchall()

    conn.close()

    content = """

    <div class="card">

        <h2>
        📜 Report History #{{ report_id }}
        </h2>

        {% if history_data %}

            {% for h in history_data %}

            <div class="report">

                <p>

                🔹

                <b>
                {{ h['action'] }}
                </b>

                </p>

                <small>
                {{ h['created_at'] }}
                </small>

            </div>

            {% endfor %}

        {% else %}

            <div class="report">

                <p>
                📭 No history saved.
                </p>

            </div>

        {% endif %}

        <div class="report-actions">

            <a
            href="/report/{{ report['category'] }}/{{ report_id }}"
            class="btn blue"
            >

            ← Back to Report

            </a>

            <a
            href="/history"
            class="btn gray"
            >

            📜 All History

            </a>

            <a
            href="/dashboard"
            class="btn gray"
            >

            📊 Dashboard

            </a>

        </div>

    </div>

    """
    return render_page(
        content,
        history_data=history_data,
        report_id=report_id,
        report=report
    )

# ============================================================
# CLEAR HISTORY
# ============================================================

@app.route(
    "/clear-history",
    methods=["POST"]
)
def clear_history():

    if not login_required():

        return redirect("/login")


    conn = get_db()


    if session.get("role") == "admin":


        conn.execute(
            "DELETE FROM history"
        )


        message = (
            "All saved history has been cleared."
        )


    else:


        conn.execute("""
            DELETE FROM history

            WHERE report_id IN (

                SELECT id
                FROM reports
                WHERE user_id=?

            )
        """, (
            session.get("user_id"),
        ))


        message = (
            "Your report history has been cleared."
        )


    conn.commit()
    conn.close()


    flash(message)


    return redirect("/history")


# ============================================================
# API - MAP REPORTS
# ============================================================

@app.route("/api/reports")
def api_reports():

    if not admin_required():

        return jsonify({
            "error": "Unauthorized"
        }), 401


    conn = get_db()


    reports = conn.execute("""
        SELECT
            id,
            category,
            report_type,
            location,
            latitude,
            longitude,
            status,
            priority

        FROM reports

        WHERE latitude IS NOT NULL

        AND longitude IS NOT NULL
    """).fetchall()


    conn.close()


    data = []


    for r in reports:

        data.append({

            "id": r["id"],

            "category": r["category"],

            "type": r["report_type"],

            "location": r["location"],

            "latitude": r["latitude"],

            "longitude": r["longitude"],

            "google_maps_url": google_maps_url_for(r["latitude"], r["longitude"]),

            "status": r["status"],

            "priority": r["priority"]

        })


    return jsonify(data)


# ============================================================
# INITIALIZE DATABASE
# ============================================================

init_db()


# ============================================================
# RUN SERVER
# ============================================================

if __name__ == "__main__":

    print()
    print("======================================")
    print("          MYCAMPUS SERVER")
    print("======================================")
    print()

    print("Website:")
    print("http://127.0.0.1:5000")

    print()

    print("Admin Login:")
    print("Admin ID: admin")
    print("Password: admin123")

    print()
    print()

    print("Student Login:")
    print("Admission Number: student")
    print("Password: student123")

    print()

    print("======================================")
    print()

    app.run(
        host="0.0.0.0",
        port=5000,
        debug=True
    )
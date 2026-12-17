# CivicTrack V4.0.0

### Public Grievance & Civic Issue Reporting Platform

CivicTrack is a web-based civic grievance reporting and management platform designed to help citizens report public infrastructure problems, track complaint progress, and improve communication between citizens and responsible administrators.

The project provides a citizen-facing reporting experience alongside authentication, complaint tracking, employee workflows, and administrative management.

**Current release:** V4.0.0 — Visual Revolution  
**Project type:** Full-stack web application  
**License:** Not yet specified

---

## Features

### Citizen
- Citizen registration and login (username + password, Argon2id)
- Submit civic complaints
- Track complaint status
- View complaint information
- Private per-user complaint history (/my-complaints)
- Responsive user interface

### Employee
- Employee account registration
- Administrator-controlled employee approval
- Employee dashboard
- Complaint management workflows
- Complaint status updates and history

### Administrator
- Administrator authentication
- Administrative dashboard
- Overview of complaint activity
- Employee approval and rejection
- Account and complaint management

### Platform
- Python HTTP server
- REST-style API endpoints
- SQLite database
- Server-side session authentication with CSRF protection and login rate limiting
- Leaflet-based map interface with OpenStreetMap

---

## Technology Stack

| Component | Technology |
|---|---|
| Frontend | HTML5, CSS3, JavaScript |
| Backend | Python |
| HTTP server | Python standard library |
| Database | SQLite |
| Authentication | Username/password, Argon2id hashing, server-side sessions |
| Maps | Leaflet and OpenStreetMap |
| Version control | Git |

CivicTrack uses a lightweight architecture without requiring a large web framework.

---

# Installation

You can download CivicTrack and run your own local instance on your computer.

## 1. Requirements

Before installing, make sure you have:

- Python 3.10 or newer
- Git (only required for cloning)
- A modern web browser
- Internet access for installing dependencies and using external services

## 2. Download CivicTrack

### Option A — Download ZIP

1. Open the [CivicTrack GitHub repository](https://github.com/gouthamrgr22-design/CivicTrack).
2. Select the `v4.0.0` release/tag.
3. Download the source ZIP archive.
4. Extract the archive.
5. Open a terminal inside the extracted `CivicTrack` directory.

### Option B — Clone using Git

```bash
git clone https://github.com/gouthamrgr22-design/CivicTrack.git

cd CivicTrack

git checkout v4.0.0
```

## 3. Create a Python virtual environment

A virtual environment keeps CivicTrack's Python dependencies separate from your system Python installation.

### Linux — Bash

```bash
python -m venv .venv

source .venv/bin/activate
```

### Arch Linux — Fish

```fish
python -m venv .venv

source .venv/bin/activate.fish
```

### Windows — PowerShell

```powershell
py -m venv .venv

.venv\Scripts\Activate.ps1
```

If PowerShell blocks activation, you can use the virtual environment's Python executable directly:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## 4. Install dependencies

With the virtual environment activated, run:

```bash
python -m pip install --upgrade pip

python -m pip install -r requirements.txt
```

CivicTrack's Python dependency list is maintained in `requirements.txt`.

## 5. Configure environment variables

Create your local environment configuration:

```bash
cp .env.example .env
```

On Windows PowerShell:

```powershell
Copy-Item .env.example .env
```

Open `.env` in your preferred editor and configure the required values.

Citizen authentication is username + password only — no Google
sign-in, email verification, or external identity provider is
required, so no environment variables are needed for local use.
Behind HTTPS, also set `CIVICTRACK_HTTPS=1` so session cookies get
the `Secure` flag.


**Important:** External service credentials are not included with the downloaded project. Each installation must use its own credentials.

Never publish your `.env` file or share API keys.

---

## 6. Start CivicTrack

From the project root, with the virtual environment activated, run:

```bash
python app/main.py
```

The application initializes its SQLite database automatically when the server starts.

You should see the server startup information in your terminal.

## 7. Open CivicTrack

Open your browser and visit:

**Citizen website**

http://127.0.0.1:8000/

**Login / registration page**

http://127.0.0.1:8000/login

**Employee dashboard**

http://127.0.0.1:8000/employee

**Administrator dashboard**

http://127.0.0.1:8000/admin

To stop the server, press:

`Ctrl + C`

---

# Initial Administrator Setup

A fresh installation does not automatically contain an administrator account.

Run the administrator setup script from the project root:

```bash
python scripts/bootstrap_admin.py
```

The script asks for the administrator's full name, username, and
password (asked twice). The account is active immediately; sign in
with that username and password.

The script prevents creating another administrator if one already exists.

---

# Database

CivicTrack uses SQLite.

The database is automatically created at:

```text
data/civictrack.db
```

Each installation maintains its own local database.

This means downloading CivicTrack does not download another user's accounts, complaints, or database records.

Before applying a schema/data migration to an existing database, Startup
creates a consistent timestamped SQLite backup beside it
(`data/civictrack.db.pre-migration-*`). Migrations are idempotent and
preserve existing complaints, history, accounts, and roles.

Keep backups of your database if you need to preserve your local data.

## Complaint map coordinates

Complaints can store latitude/longitude plus a resolution level
(`coordinates`, `address`, `street`, `locality`, `village`, `town`,
`city`, `district`). Map-picked points are stored directly. When a
complaint is typed in without a map point, CivicTrack resolves it with
OpenStreetMap Nominatim, rate limited to one request per second and
cached locally in the `geocode_cache` table. Only the location text is
sent to the provider.

To map complaints that already exist, preview on a copy first:

```bash
cp data/civictrack.db /tmp/civictrack-copy.db

python scripts/geocode_complaints.py --database /tmp/civictrack-copy.db
```

Apply to the real database (a backup is created first):

```bash
python scripts/geocode_complaints.py --apply
```

Locations that cannot be reliably resolved stay unmapped and are listed
by the script. Re-running the script is safe: resolved locations are
skipped and cached lookups make no new provider requests.

---

# Project Structure

```text
CivicTrack/
├── app/
│   ├── core/
│   ├── models/
│   ├── routes/
│   ├── services/
│   ├── static/
│   │   ├── css/
│   │   ├── images/
│   │   └── js/
│   ├── templates/
│   └── main.py
├── data/
├── docs/
├── scripts/
├── tests/
├── .env.example
├── .gitignore
├── requirements.txt
└── README.md
```

---

# Troubleshooting

### Python command not found

Check your Python installation:

```bash
python --version
```

On Windows, try:

```powershell
py --version
```

### Dependency installation fails

Make sure your virtual environment is activated, then run:

```bash
python -m pip install -r requirements.txt
```

### Port 8000 is already in use

Another application may already be using port 8000. Stop that application before starting CivicTrack.

### Employee dashboard redirects to login

Employee and admin areas require an active account with the right
role. Citizens can register at `/login`; employees register through
the API with a department and must be approved by an administrator
at `/admin` before they can sign in.

### Database problems

Stop the application and check that the `data` directory is writable.

Do not delete your database unless you intentionally want to remove your local application data.

---

# Security Notes

- Never commit `.env` or API keys.
- Never publish private database files.
- Do not reuse another installation's administrator credentials.
- Employee accounts require administrator approval.
- Use HTTPS and appropriate production security configuration before making an instance publicly accessible.

**Local installation is intended for personal or development use.** The development server binds to `127.0.0.1` and is not configured as a public production hosting server.

---

# Contributing

Contributions, bug reports, suggestions, and improvements are welcome.

If you want to contribute:

1. Fork the repository.
2. Create a feature branch.
3. Make your changes.
4. Test your changes.
5. Submit a pull request.

---

# Project Vision

CivicTrack aims to make civic issue reporting more accessible, transparent, and manageable through technology.

The long-term goal is to develop a reliable platform connecting citizens, employees, and administrators through a structured grievance management workflow.

---

## Repository

**GitHub:** https://github.com/gouthamrgr22-design/CivicTrack

**Release:** V4.0.0 — Visual Revolution

**Developed with Python, SQLite, HTML, CSS, and JavaScript.**

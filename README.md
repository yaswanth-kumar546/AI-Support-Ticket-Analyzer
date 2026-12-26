# Support Ticket Analyzer

A web app that imports customer support tickets from a CSV file, checks every row, and stores the tickets in a database.

##Features
- Upload tickets from a CSV file in the browser
- Skip invalid rows and report how many were added, updated, or unchanged
- Reject files that are too large or not CSV
- Upload the same file again without creating duplicates
- 12 automated tests

## Tech stack
FastAPI, SQLAlchemy, pandas, SQLite (local), PostgreSQL (Docker), JavaScript, pytest

##Run it on Windows
```
python -m venv .venv
.venv\Scripts\activate
python -m pip install -r requirements.txt
python -m uvicorn app.main:app 
```
Open http://127.0.0.1:8000 and upload `data/sample_tickets.csv`.
##Run it with Docker
```
docker compose up --build
```
### CSV format
| columns | Names |
|:--|:--|
| Required | `ticket-id`, `created-at`, `subject`, `description` |
|Optional | `resolved_at`, `category`, `priority` |

## Run the test
```
python -m pytest
```

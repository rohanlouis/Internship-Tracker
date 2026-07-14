# Internship Tracker AI

A one-file Python internship tracker with auth, internships, reminders, interview prep, analytics, exports, and optional AI.

## MVP

- sign up / login
- user profile
- add / edit / delete internships
- save company, role, location, link, dates, recruiter info, salary, and notes
- track status
- dashboard, calendar, reminders, interview prep, analytics, and AI tools

## Tech

- Python
- Streamlit
- Local SQLite
- OpenAI API for the optional AI features

## Run

```bash
cd internship-tracker-python
pip install -r requirements.txt
streamlit run internship_tracker.py
```

## File layout

The app is intentionally kept in one Python file:

- `internship_tracker.py`

## Environment

Optional:

- `OPENAI_API_KEY` for AI features
- `OPENAI_MODEL` to override the default model

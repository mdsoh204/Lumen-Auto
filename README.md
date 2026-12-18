# Lumen Auto

A responsive vehicle-selling landing page with Flask, MySQL, and MongoDB.

## Run locally

```powershell
Copy-Item .env.example .env
# Edit .env with your MySQL and MongoDB credentials.
py -m pip install -r requirements.txt
py app.py
```

Open `http://127.0.0.1:5000` in a browser.

On startup, the application creates the MySQL `valuation_requests` table from `database/mysql_schema.sql`, as well as the required MongoDB indexes.

## Included

- Original Lumen Auto visual identity and responsive landing page
- Custom hero lightscape in `static/images/hero-lightscape.png`
- CSS motion with a reduced-motion fallback
- Mobile navigation and smooth in-page navigation
- CSS car-and-wind animation in the landing-page hero
- Browser form validation plus Flask endpoints for valuation requests and reviews
- MySQL persistence for valuation and inspection requests
- MongoDB customer profiles and review submissions

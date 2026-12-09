"""Local booking example for Tidewater Kayak Hire."""

import os
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, HTTPServer

DATABASE = "tidewater.sqlite3"
TEST_PAYMENT_KEY = os.environ.get("TIDEWATER_TEST_PAYMENT_KEY")
BOOKINGS_TABLE = (
    "CREATE TABLE IF NOT EXISTS bookings (id INTEGER PRIMARY KEY, status TEXT NOT NULL CHECK (status IN ('requested', 'confirmed')))"
)


class BookingHandler(BaseHTTPRequestHandler):
    def do_POST(self):
        if self.path != "/bookings":
            self.send_error(404)
            return
        with closing(sqlite3.connect(DATABASE)) as database, database:
            booking = database.execute("INSERT INTO bookings (status) VALUES ('requested')")
        self.send_response(201)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(f"Booking {booking.lastrowid} requested.\n".encode())


if __name__ == "__main__":
    # Run python3 code/app.py from the example directory to seed one confirmed and one requested booking and start the local server.
    with closing(sqlite3.connect(DATABASE)) as database, database:
        database.execute(BOOKINGS_TABLE)
        database.executemany(
            "INSERT OR IGNORE INTO bookings (id, status) VALUES (?, ?)",
            [(1, "confirmed"), (2, "requested")],
        )
    with HTTPServer(("127.0.0.1", 8000), BookingHandler) as server:
        server.serve_forever()

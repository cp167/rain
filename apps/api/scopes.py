"""Google permission names ("scopes") used by Rain.

A scope is one specific permission the user grants on Google's consent
screen. Rain asks for the identity scopes at sign-in and for the others only
when the user chooses to connect their Google apps.

This file has no imports on purpose, so both the sign-in code and the tools
can use it without importing each other.
"""

# Who the user is. Requested at every sign-in.
BASE_SCOPES = "openid email profile"

# Read and write events on the user's calendars.
CALENDAR_SCOPE = "https://www.googleapis.com/auth/calendar.events"

# Read emails. Does not allow sending, deleting or changing anything.
GMAIL_READ_SCOPE = "https://www.googleapis.com/auth/gmail.readonly"

# Find and read files in Google Drive, including Docs, Sheets and Slides.
# Read-only: Rain can't edit, share or delete anything.
DRIVE_READ_SCOPE = "https://www.googleapis.com/auth/drive.readonly"

# Everything requested when the user clicks "Connect Google apps".
CONNECT_SCOPES = f"{BASE_SCOPES} {CALENDAR_SCOPE} {GMAIL_READ_SCOPE} {DRIVE_READ_SCOPE}"

# Plain names for error messages.
SCOPE_LABELS = {
    CALENDAR_SCOPE: "Google Calendar",
    GMAIL_READ_SCOPE: "Gmail",
    DRIVE_READ_SCOPE: "Google Drive",
}

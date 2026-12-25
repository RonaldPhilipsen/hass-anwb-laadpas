"""Constants for the ANWB Laadpas integration."""

from datetime import timedelta

DOMAIN = "anwb_laadpas"

API_URL = "https://api.deftpower.com/app-backend/"
AUTH_URL = "https://account.deftpower.com"

# Fixed values from the ANWB Laadpas app. They identify the app, not a user.
CLIENT_ID = "fd0addd9-7ef0-48cb-b4bc-19373e6203a7"
TENANT_ID = "468e5c33-2b83-42f6-a623-a7305e77dcc0"
REDIRECT_URI = "nl.anwb.laadpas:/callback"
SCOPE = "openid app-backend offline_access"
APP_HEADERS = {
    "Ocp-Apim-Subscription-Key": "6837277c24284370b90beb35b8fe469b",
    "Accept-Language": "nl",
    "X-App-Version": "2.5.1",
    "X-App-Platform": "android",
}

INTERVAL_IDLE = timedelta(minutes=15)
INTERVAL_ACTIVE = timedelta(minutes=2)
INTERVAL_HISTORY = timedelta(hours=24)

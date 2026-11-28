from waitress import serve
from app import app, HILOS_WAITRESS

serve(app, host="0.0.0.0", port=5001, threads=HILOS_WAITRESS)

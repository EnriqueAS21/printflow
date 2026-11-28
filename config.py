import os

from dotenv import load_dotenv
from flask_sqlalchemy import SQLAlchemy

load_dotenv()

# SQL_ECHO=1 imprime cada consulta SQL; solo para desarrollo.
db = SQLAlchemy(engine_options={'echo': True} if os.environ.get('SQL_ECHO') == '1' else None)

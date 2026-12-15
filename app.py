from flask import Flask
from db import CommsDb

app = Flask(__name__)
comms = CommsDb()

@app.route("/")
def home():
    return "Hello, World!"
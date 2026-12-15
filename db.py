import sqlite3
from datetime import datetime
import os
import time

class CommsDb:
    def __init__(self):
        self.db = sqlite3.connect("comms.db")
        self.current = self.db.cursor()

        self.current.execute("CREATE TABLE IF NOT EXISTS communications(message, agent_name, timestamp)")
        self.db.commit()

    def send_message(self, name, message):
        timestamp = datetime.now().strftime("%H:%M:%S")

        self.current.execute("INSERT INTO communications VALUES (?, ?, ?)", (message, name, timestamp))
        self.db.commit()

        return current.execute("SELECT message FROM communications").fetchall()[-1]

    def read_messages(self):
        messages = self.current.execute("SELECT agent_name, message, timestamp FROM communications").fetchall()
        return messages

    def open(self):
        self.db = sqlite3.connect("comms.db")
        self.current = self.db.cursor()

        self.current.execute("CREATE TABLE IF NOT EXISTS communications(message, agent_name, timestamp)")
        self.db.commit()

    def clean(self):
        self.current.execute("DELETE FROM communications WHERE rowid NOT IN (SELECT rowid FROM communications ORDER BY rowid DESC LIMIT 5)")
        self.db.commit()
        self.current.close()
        self.db.close()


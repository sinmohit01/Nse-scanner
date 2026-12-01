#!/bin/bash
cd "/Users/mohitsingh/Documents/Nse bulk deal"
(sleep 2 && open "http://localhost:8000") &
/opt/homebrew/bin/python3.12 live_server.py

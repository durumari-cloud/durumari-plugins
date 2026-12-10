"""Find decisions, unfinished work and documents on this device for a selected import.

Everything here runs on the person's machine. Sessions are read for a few structured
signals (answered questions, approved plans, plan tools, closing recaps and explicit
"Decision:" lines) and never leave the device as transcripts. Vault notes and folder
documents keep their own text. Secret-shaped lines and `.env` files are dropped.

The drafts go to the server only encrypted; the key stays in the browser address
fragment, and the person picks what to save in the ordinary import preview.
"""

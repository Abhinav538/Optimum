"""Claude integration: English description -> model IR, and short grounded explanations.

Claude never writes code that runs on the server. It returns JSON constrained to the IR
schema (structured outputs); the deterministic validator then decides what to do with it.
"""

"""Fonctions de formatage des temps."""


def format_milliseconds(milliseconds):
    """Formate une durée en millisecondes sous la forme heures:minutes:secondes."""
    total_seconds = max(0, int(milliseconds) // 1000)
    hours, remainder = divmod(total_seconds, 3600)
    minutes, seconds = divmod(remainder, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}"

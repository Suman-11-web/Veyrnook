"""Compatibility entry point for local development and existing WSGI launchers."""
from veyrnook.wsgi import application

app = application

if __name__ == "__main__":
    import sys
    from django.core.management import execute_from_command_line

    execute_from_command_line([sys.argv[0], "runserver", *sys.argv[1:]])

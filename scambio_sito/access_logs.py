from gunicorn.glogging import Logger


_PRIVATE_PATHS = (
    '/moderazione/approve/',
    '/moderazione/reject/',
    '/verify-email/',
    '/password-reset-confirm/',
    '/newsletter/unsubscribe/',
)


class PrivatePathLogger(Logger):
    def atoms(self, resp, req, environ, request_time):
        atoms = super().atoms(resp, req, environ, request_time)
        path = environ.get('PATH_INFO', '')
        for prefix in _PRIVATE_PATHS:
            if path.startswith(prefix):
                atoms['U'] = prefix + '[redacted]'
                break
        return atoms

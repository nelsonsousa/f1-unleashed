"""Pdfminer nextobject patch."""

import logging

_PINNED_PDFMINER_VERSION = "20251230"

_log = logging.getLogger(__name__)

_applied = False


def _build_patched_nextobject(psparser):
    def nextobject(self):
        while not self.results:
            (pos, tok) = self.nexttoken()
            if isinstance(tok, (int, float, bool, str, bytes, psparser.PSLiteral)):
                self.push((pos, tok))
            elif tok == psparser.KEYWORD_ARRAY_BEGIN:
                self.start_type(pos, "a")
            elif tok == psparser.KEYWORD_ARRAY_END:
                try:
                    self.push(self.end_type("a"))
                except psparser.PSTypeError:
                    if psparser.settings.STRICT:
                        raise
            elif tok == psparser.KEYWORD_DICT_BEGIN:
                self.start_type(pos, "d")
            elif tok == psparser.KEYWORD_DICT_END:
                try:
                    (pos, objs) = self.end_type("d")
                    if len(objs) % 2 != 0:
                        error_msg = f"Invalid dictionary construct: {objs!r}"
                        raise psparser.PSSyntaxError(error_msg)
                    d = {
                        psparser.literal_name(k): v
                        for (k, v) in psparser.choplist(2, objs)
                        if v is not None
                    }
                    self.push((pos, d))
                except psparser.PSTypeError:
                    if psparser.settings.STRICT:
                        raise
            elif tok == psparser.KEYWORD_PROC_BEGIN:
                self.start_type(pos, "p")
            elif tok == psparser.KEYWORD_PROC_END:
                try:
                    self.push(self.end_type("p"))
                except psparser.PSTypeError:
                    if psparser.settings.STRICT:
                        raise
            elif isinstance(tok, psparser.PSKeyword):
                if psparser.log.isEnabledFor(logging.DEBUG):
                    psparser.log.debug(
                        f"do_keyword: pos={pos!r}, tok={tok!r}, "
                        f"stack={self.curstack!r}"
                    )
                self.do_keyword(pos, tok)
            else:
                psparser.log.error(
                    f"unknown tok: pos={pos!r}, "
                    f"tok={tok!r}, stack={self.curstack!r}"
                )
                self.do_keyword(pos, tok)
                raise psparser.PSException
            if self.context:
                continue
            else:
                self.flush()
        obj = self.results.pop(0)
        try:
            psparser.log.debug(f"nextobject: {obj!r}")
        except Exception:
            psparser.log.debug("nextobject: (unprintable object)")
        return obj

    return nextobject


def apply() -> bool:
    global _applied
    if _applied:
        return True
    try:
        import pdfminer

        installed = getattr(pdfminer, "__version__", None)
        if installed != _PINNED_PDFMINER_VERSION:
            _log.warning(
                "pdfminer.six %r is installed but this perf patch was "
                "written against %r; leaving PSStackParser.nextobject "
                "unpatched (falls back to pdfminer's own, slower, "
                "behaviour). Re-check app/services/_pdfminer_nextobject_"
                "patch.py against the new version.",
                installed, _PINNED_PDFMINER_VERSION,
            )
            return False

        from pdfminer import psparser

        if not hasattr(psparser, "PSStackParser") or not hasattr(
            psparser.PSStackParser, "nextobject"
        ):
            _log.warning(
                "pdfminer.psparser.PSStackParser.nextobject not found as "
                "expected; leaving pdfminer unpatched."
            )
            return False

        psparser.PSStackParser.nextobject = _build_patched_nextobject(psparser)
        _applied = True
        return True
    except Exception:
        _log.warning(
            "Failed to apply the pdfminer nextobject perf patch; "
            "continuing unpatched.", exc_info=True,
        )
        return False


apply()

"""Explicit local sign-in and one-shot Russian plan streaming probe."""

import argparse
import sys

from . import auth, storage
from .provider import ProbeError, list_models, stream_text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="allow official OpenAI network operations")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("login", help="continue with ChatGPT in the system browser")
    commands.add_parser("models", help="list visible models for this plan")
    commands.add_parser("logout", help="revoke the renewable session and erase local tokens")
    probe = commands.add_parser("probe", help="send exactly one synthetic Russian request")
    probe.add_argument("--model", required=True)
    probe.add_argument("--credits-off", action="store_true",
                       help="confirm the selected personal account cannot spend app credits")
    args = parser.parse_args(argv)
    if not args.live:
        parser.error("network operations require --live")
    if args.command == "probe" and not args.credits_off:
        parser.error("probe requires --credits-off after checking ChatGPT Settings > Usage")

    try:
        with storage.profile_store() as path:
            if args.command == "login":
                auth.sign_in(path)
                print("ChatGPT identity verified. Plan scopes granted.")
            elif args.command == "logout":
                if not auth.logout(path):
                    print("Local tokens removed. Remote revocation unconfirmed. Check ChatGPT login connections.")
                    return 1
                print("Signed out. Local tokens cleared.")
            else:
                token = auth.access_token(path)
                models = list_models(token)
                if args.command == "models":
                    for slug in models:
                        print(slug)
                    if not models:
                        raise ProbeError("No visible models in the authorized catalog.")
                else:
                    if args.model not in models:
                        raise ProbeError("Selected model unavailable in the authorized catalog.")
                    print(f"Live plan probe using {args.model}. One synthetic Russian request.", flush=True)

                    def show(delta):
                        print("".join(c for c in delta if c.isprintable() or c in "\n\t"),
                              end="", flush=True)

                    try:
                        first, completed, count = stream_text(token, args.model, show)
                    finally:
                        print()
                    print(f"response.completed | deltas={count} | first={first:.3f}s | total={completed:.3f}s")
    except ProbeError as error:
        print(error, file=sys.stderr)
        return 1
    except OSError:
        print("Local Jarvis could not access local storage, the browser, or the loopback listener.",
              file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Local Jarvis probe cancelled.", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

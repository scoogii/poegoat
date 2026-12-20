"""Build PoE2 trade2 prefilled links from a query JSON (two formats)."""
import json, gzip, base64, urllib.parse, sys

def q_link(body, league, realm="poe2"):
    # Format A (Exiled-Exchange-2): ?q=<JSON of full body {query, sort}>
    return (f"https://www.pathofexile.com/trade2/search/{realm}/{urllib.parse.quote(league)}"
            f"?q={urllib.parse.quote(json.dumps(body, separators=(',',':')))}")

def b64_link(query, league, realm="poe2"):
    # Format B (Path of Building PoE2): /<base64url(gzip(JSON of query object only))>
    raw = gzip.compress(json.dumps(query, separators=(',',':')).encode())
    enc = base64.b64encode(raw).decode().replace('+','-').replace('/','_')
    return f"https://www.pathofexile.com/trade2/search/{realm}/{urllib.parse.quote(league)}/{enc}"

if __name__ == "__main__":
    body = json.load(open(sys.argv[1]))
    league = sys.argv[2] if len(sys.argv) > 2 else "Conquerors of Wraeclast"
    print("A:", q_link(body, league)); print(); print("B:", b64_link(body["query"], league))

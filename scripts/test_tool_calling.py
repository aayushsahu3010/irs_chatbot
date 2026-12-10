#!/usr/bin/env python3
"""Test tool calling against vLLM server on port 8000.

Usage:
    python scripts/test_tool_calling.py
    python scripts/test_tool_calling.py --endpoint http://127.0.0.1:8000/v1 --model ocr-32b
"""
import argparse
import json
import os
import sys
import urllib.request
import urllib.error

def main():
    parser = argparse.ArgumentParser(description="Test vLLM tool calling on :8000")
    parser.add_argument("--endpoint", default=os.getenv("LLM_BASE_URL", "http://127.0.0.1:8000/v1"))
    parser.add_argument("--model", default=os.getenv("LLM_MODEL", "ocr-32b"))
    args = parser.parse_args()

    url = args.endpoint.rstrip("/") + "/chat/completions"
    payload = {
        "model": args.model,
        "messages": [
            {"role": "user", "content": "What is the weather in Raipur?"}
        ],
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": "get_weather",
                    "description": "Get the current weather for a given city",
                    "parameters": {
                        "type": "object",
                        "properties": {
                            "city": {"type": "string", "description": "City name"}
                        },
                        "required": ["city"]
                    }
                }
            }
        ],
        "tool_choice": "auto"
    }

    print(f"Testing tool calling at {url} with model '{args.model}'...")
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"}
    )
    if os.getenv("LLM_API_KEY"):
        req.add_header("Authorization", f"Bearer {os.getenv('LLM_API_KEY')}")

    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            res = json.loads(r.read())
            msg = res["choices"][0]["message"]
            print("Message output:", json.dumps(msg, indent=2, ensure_ascii=False))
            tool_calls = msg.get("tool_calls")
            if tool_calls:
                print("\nSUCCESS: Model returned tool_calls! Automatic tool calling is fully working.")
                for tc in tool_calls:
                    print(f"  -> Function: {tc.get('function', {}).get('name')}({tc.get('function', {}).get('arguments')})")
                sys.exit(0)
            else:
                print("\nWARNING: Model responded without tool_calls. Check model support for function calling.")
                sys.exit(1)
    except urllib.error.URLError as e:
        print(f"\nERROR: Failed to connect to {url}: {e}")
        sys.exit(2)

if __name__ == "__main__":
    main()

"""Count piped output with o200k_base. First use may need the public tokenizer data."""

import sys

import tiktoken


def main() -> None:
    body = sys.stdin.buffer.read().decode("utf-8").replace("\r\n", "\n")
    print(len(tiktoken.get_encoding("o200k_base").encode_ordinary(body)))


if __name__ == "__main__":
    main()

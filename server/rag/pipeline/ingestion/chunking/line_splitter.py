"""LangChain line windows used inside the existing heading/entity boundaries."""
from langchain_text_splitters import RecursiveCharacterTextSplitter, TextSplitter


class LineTextSplitter(TextSplitter):
    def __init__(self, max_words=256, max_lines=24, overlap_lines=2):
        if max_words < 2 or max_lines < 1 or not 0 <= overlap_lines < max_lines:
            raise ValueError("Invalid line chunking limits")
        super().__init__(chunk_size=max_words, chunk_overlap=0,
                         length_function=lambda s: len(s.split()))
        self.max_words, self.max_lines = max_words, max_lines
        self.overlap_lines = overlap_lines

    def split_text(self, text):
        lines = text.splitlines(keepends=True)
        chunks, start = [], 0
        fallback = RecursiveCharacterTextSplitter(
            chunk_size=self.max_words, chunk_overlap=0,
            length_function=lambda s: len(s.split()), separators=[" ", ""],
        )
        while start < len(lines):
            end, words = start, 0
            while end < len(lines) and end - start < self.max_lines:
                count = len(lines[end].split())
                if end > start and words + count > self.max_words:
                    break
                words += count
                end += 1
                if words >= self.max_words:
                    break
            chunk = "".join(lines[start:end]).strip()
            if chunk:
                chunks.extend(fallback.split_text(chunk) if words > self.max_words else [chunk])
            if end == len(lines):
                break
            overlap = min(self.overlap_lines, end - start - 1)
            # Overlap must not consume most of the next window's word budget.
            while overlap and len("".join(lines[end - overlap:end]).split()) > self.max_words // 4:
                overlap -= 1
            start = end - overlap
        return chunks

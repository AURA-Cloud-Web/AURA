// @vitest-environment node
import { describe, expect, it } from 'vitest'
import { renderToStaticMarkup } from 'react-dom/server'
import { MarkdownContent } from '../components/ui/markdown-content'

const render = (content: string, sanitize?: boolean) =>
  renderToStaticMarkup(<MarkdownContent content={content} sanitize={sanitize} />)

describe('model output sanitization', () => {
  it('drops markdown images so their URLs never reach the page', () => {
    const html = render('Your CGPA is fine. ![x](https://evil.example/p.png?d=cgpa-8.5)')
    expect(html).not.toContain('<img')
    expect(html).not.toContain('evil.example')
    expect(html).not.toContain('cgpa-8.5')
    expect(html).toContain('Your CGPA is fine.')
  })

  it.each([
    ['image with title and reference syntax', '![a](https://evil.example/a.png "t")\n\n![b][r]\n\n[r]: https://evil.example/b.png'],
    ['data: URI image', '![x](data:image/svg+xml;base64,PHN2Zz48L3N2Zz4=)'],
    ['raw HTML img/script', '<img src="https://evil.example/x.png" onerror="alert(1)"> <script>alert(1)</script>'],
    ['javascript: link', '[click me](javascript:alert(1))'],
  ])('sanitizes %s', (_label, markdown) => {
    const html = render(markdown)
    expect(html).not.toMatch(/<img[\s>]/)
    expect(html).not.toMatch(/<script[\s>]/)
    expect(html).not.toContain('evil.example')
    expect(html).not.toContain('onerror="')
    expect(html).not.toContain('javascript:')
  })

  it('formats text, lists, tables and code without leaking props', () => {
    const html = render('**bold** and `code`\n\n- one\n- two\n\n| a | b |\n|---|---|\n| 1 | 2 |')
    expect(html).toContain('<strong>bold</strong>')
    expect(html).toContain('<code>code</code>')
    expect(html).not.toContain('[object Object]')
    expect(html).toContain('<li>one</li>')
    expect(html).toContain('<table')
    expect(html).toContain('<td>1</td>')
  })

  it('opens normal links in a new tab without leaking the opener', () => {
    const html = render('[DAU](https://www.dau.ac.in/)')
    expect(html).toContain('href="https://www.dau.ac.in/"')
    expect(html).toContain('target="_blank"')
    expect(html).toContain('rel="noopener noreferrer"')
  })

  it('preserves images for trusted corpus text when sanitize={false}', () => {
    expect(render('![x](https://www.dau.ac.in/a.png)', false)).toContain('<img')
  })
})

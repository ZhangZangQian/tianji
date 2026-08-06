import { memo } from 'react'
import ReactMarkdown from 'react-markdown'
import rehypeHighlight from 'rehype-highlight'
import remarkGfm from 'remark-gfm'

import 'highlight.js/styles/github.css'
import './markdown.css'

export const MarkdownMessage = memo(function MarkdownMessage({
  text,
  inverted = false,
}: {
  text: string
  inverted?: boolean
}) {
  return (
    <div className={`tianji-markdown${inverted ? ' tianji-markdown--inverted' : ''}`}>
      <ReactMarkdown remarkPlugins={[remarkGfm]} rehypePlugins={[rehypeHighlight]}>
        {text}
      </ReactMarkdown>
    </div>
  )
})

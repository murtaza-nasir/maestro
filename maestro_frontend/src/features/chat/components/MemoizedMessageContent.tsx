import React from 'react'

interface MemoizedMessageContentProps {
  messageId: string
  content: string
  children: React.ReactNode
}

/**
 * Skips re-rendering a message's (expensive) markdown subtree unless its id or content
 * changed, so while one message streams the rest of the conversation stays untouched.
 * The children are the already-built markdown element; they are intentionally not compared.
 */
export const MemoizedMessageContent = React.memo(
  ({ children }: MemoizedMessageContentProps) => <>{children}</>,
  (prev, next) => prev.messageId === next.messageId && prev.content === next.content
)
MemoizedMessageContent.displayName = 'MemoizedMessageContent'

import { Badge, Flex, Tag, Typography } from 'antd'

import { useAuthStore } from '@/features/auth-session/model/auth-store'

export function AppHeader() {
  const authenticated = useAuthStore((state) => Boolean(state.token))
  return (
    <Flex align="center" justify="space-between" style={{ height: '100%', paddingInline: 24 }}>
      <Flex align="center" gap={10}>
        <Typography.Text strong>Intelligent Operations Agent</Typography.Text>
        <Tag color="blue">Pilot</Tag>
      </Flex>
      <Flex align="center" gap={16}>
        <Badge status="success" text="API ready" />
        <Typography.Text type="secondary">
          {authenticated ? 'Authenticated session' : 'No bearer token'}
        </Typography.Text>
      </Flex>
    </Flex>
  )
}

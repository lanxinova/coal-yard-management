import { useState } from 'react'
import { Alert, Button, Card, Form, Input, InputNumber } from 'antd'
import { exportStockout } from '../api'

export default function EvidenceExport() {
  const [result, setResult] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  async function submit(values: { id: number; offset: number; evidence: string }) {
    setBusy(true)
    setError('')
    setResult('')
    try {
      const data = await exportStockout(values.id, values.offset, values.evidence)
      setResult(JSON.stringify(data, null, 2))
    } catch (err: any) {
      setError(JSON.stringify(err?.response?.data?.detail ?? err?.detail ?? err?.message ?? '导出失败'))
    } finally {
      setBusy(false)
    }
  }
  return <Card title="出场依据导出">
    <Form layout="vertical" initialValues={{offset: 480}} onFinish={submit} onValuesChange={() => setResult('')}>
      <Form.Item name="id" label="已完成出场单 ID" rules={[{required:true}]}><InputNumber min={1} precision={0}/></Form.Item>
      <Form.Item name="offset" label="原始记录 UTC 偏移（分钟）" rules={[{required:true}]}><InputNumber min={-840} max={840}/></Form.Item>
      <Form.Item name="evidence" label="时间依据" rules={[{required:true,whitespace:true}]}><Input/></Form.Item>
      <Button htmlType="submit" type="primary" loading={busy}>导出依据</Button>
    </Form>
    {error && <Alert type="error" message={error}/>}
    {result && <Input.TextArea aria-label="导出 JSON" readOnly rows={12} value={result}/>}
  </Card>
}

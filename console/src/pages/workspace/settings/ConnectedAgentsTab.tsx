import { useState } from 'react';

import { useApiMutation } from '@/api/hooks';

import {
	disconnectClient,
	mcpKeys,
	removeClient,
	useMcpActivity,
	useMcpClients,
	useMcpConnections,
	useMcpStatus,
	type McpActivity,
	type McpClient,
	type McpConnection,
} from '@/api/mcp';

import { formatDateTime, timeAgo } from '@/format/time';

import {
	Badge,
	Banner,
	Button,
	Card,
	CardBody,
	CardHeader,
	CodeBlock,
	ConfirmModal,
	EmptyState,
	ErrorState,
	Icon,
	Table,
	toast,
	type Column,
} from '@/ui';

import { SettingsSkeleton } from './GeneralTab';

// Tool names as people read them in the activity list.
const TOOL_LABELS: Record<string, string> = {
	create_app: 'Created an app',
	start_change: 'Started a change',
	answer_questions: 'Answered the analyst',
	upload_document: 'Added documents',
	update_spec: 'Edited the spec',
	resolve_decisions: 'Confirmed assumptions',
	approve_and_build: 'Approved and started a build',
	continue_build: 'Continued a build',
	abort_build: 'Stopped a build',
	discard_session: 'Discarded a change',
	get_test_credentials: 'Read test-user passwords',
};

const toolLabel = (tool: string) => TOOL_LABELS[tool] ?? tool.replace(/_/g, ' ');

function copy(text: string) {
	navigator.clipboard.writeText(text).then(
		() => toast.success('Copied'),
		() => toast.error('Could not copy; select the text instead.'),
	);
}

function HowToConnect({ url }: { url: string }) {
	const command = `claude mcp add --transport http zango ${url}`;
	return (
		<Card>
			<CardHeader title="Connect an agent" />
			<CardBody className="space-y-3">
				<p className="text-t2">
					Agents connect to this address. Each person signs in with their Zango login and chooses
					what the agent may do; it then builds apps as them.
				</p>
				<div className="flex items-center gap-2">
					<code className="mono min-w-0 flex-1 truncate rounded-md border border-border bg-bg px-2 py-1.5 text-[12px] text-t1">
						{url}
					</code>
					<Button size="sm" icon="copy" onClick={() => copy(url)}>
						Copy
					</Button>
				</div>
				<div>
					<b className="mb-1 block text-t1">Claude Code</b>
					<CodeBlock>{command}</CodeBlock>
				</div>
				<p className="text-t3">
					In claude.ai or Claude Desktop, add a custom connector with this address. A Slack bot or
					another server-side agent is registered by an admin:{' '}
					<code className="mono">manage.py agent_mode_mcp_client register</code>.
				</p>
			</CardBody>
		</Card>
	);
}

function ConnectionsCard() {
	const connections = useMcpConnections();
	const [pending, setPending] = useState<McpConnection | null>(null);
	const disconnect = useApiMutation({
		fn: (c: McpConnection) => disconnectClient(c.client_id),
		invalidate: [mcpKeys.connections],
		success: (_r, c) => `${c.name} disconnected`,
		onSuccess: () => setPending(null),
	});

	const columns: Column<McpConnection>[] = [
		{
			key: 'name',
			header: 'Agent',
			cell: (c) => (
				<div className="min-w-0">
					<b className="block text-t1">{c.name}</b>
					<small className="text-t3">
						{c.sessions} build session{c.sessions === 1 ? '' : 's'}
					</small>
				</div>
			),
		},
		{
			key: 'scopes',
			header: 'May',
			cell: (c) => (
				<div className="flex flex-wrap gap-1">
					{c.scopes.map((s) => (
						<Badge key={s} tone={s === 'credentials:read' ? 'amber' : 'gray'}>
							{s}
						</Badge>
					))}
				</div>
			),
		},
		{
			key: 'apps',
			header: 'Apps',
			cell: (c) =>
				c.apps.length ? c.apps.map((a) => a.name).join(', ') : <span className="text-t3">All</span>,
		},
		{
			key: 'used',
			header: 'Last used',
			cell: (c) => (
				<span title={formatDateTime(c.last_used_at)}>
					{c.last_used_at ? timeAgo(c.last_used_at) : <span className="text-t3">Never</span>}
				</span>
			),
		},
		{
			key: 'actions',
			header: '',
			align: 'right',
			cell: (c) => (
				<Button size="sm" variant="danger" onClick={() => setPending(c)}>
					Disconnect
				</Button>
			),
		},
	];

	return (
		<div className="space-y-2">
			<h3 className="font-semibold text-t1">Agents acting for you</h3>
			<Table
				columns={columns}
				rows={connections.data}
				rowKey={(c) => c.client_id}
				loading={connections.isLoading}
				error={connections.error}
				onRetry={() => connections.refetch()}
				empty={<EmptyState title="No agents connected">When you approve an agent, it shows up here.</EmptyState>}
			/>
			<ConfirmModal
				open={!!pending}
				onOpenChange={(o) => !o && setPending(null)}
				title={`Disconnect ${pending?.name ?? ''}?`}
				confirmLabel="Disconnect"
				danger
				loading={disconnect.isPending}
				onConfirm={() => pending && disconnect.mutate(pending)}
			>
				It can no longer act for you. Apps it built stay as they are. To use it again, connect it and
				approve it once more.
			</ConfirmModal>
		</div>
	);
}

function ClientsCard() {
	const clients = useMcpClients(true);
	const [pending, setPending] = useState<McpClient | null>(null);
	const remove = useApiMutation({
		fn: (c: McpClient) => removeClient(c.client_id),
		invalidate: [mcpKeys.clients, mcpKeys.connections],
		success: (_r, c) => `${c.name} removed`,
		onSuccess: () => setPending(null),
	});
	const columns: Column<McpClient>[] = [
		{
			key: 'name',
			header: 'Client',
			cell: (c) => (
				<div className="min-w-0">
					<b className="block text-t1">{c.name}</b>
					<small className="mono text-t3">{c.client_id.slice(0, 12)}…</small>
				</div>
			),
		},
		{
			key: 'origin',
			header: 'Added',
			cell: (c) => (
				<div>
					<span className="block">{c.origin}</span>
					<small className="text-t3">
						{c.grant_type === 'client-credentials' ? 'Service account' : c.redirect_hosts.join(', ')}
					</small>
				</div>
			),
		},
		{ key: 'people', header: 'People', cell: (c) => c.people },
		{
			key: 'live',
			header: 'Signed in',
			cell: (c) =>
				c.live_tokens ? (
					<Badge tone="green" dot>
						{c.live_tokens}
					</Badge>
				) : (
					<span className="text-t3">—</span>
				),
		},
		{
			key: 'actions',
			header: '',
			align: 'right',
			cell: (c) => (
				<Button size="sm" variant="danger" onClick={() => setPending(c)}>
					Remove
				</Button>
			),
		},
	];
	return (
		<div className="space-y-2">
			<h3 className="font-semibold text-t1">All registered clients</h3>
			<Table
				columns={columns}
				rows={clients.data}
				rowKey={(c) => c.client_id}
				loading={clients.isLoading}
				error={clients.error}
				onRetry={() => clients.refetch()}
				empty={<EmptyState title="No clients yet">Claude registers itself the first time someone connects it.</EmptyState>}
			/>
			<ConfirmModal
				open={!!pending}
				onOpenChange={(o) => !o && setPending(null)}
				title={`Remove ${pending?.name ?? ''}?`}
				confirmLabel="Remove client"
				danger
				loading={remove.isPending}
				onConfirm={() => pending && remove.mutate(pending)}
			>
				Everyone who connected it is signed out of it, and it has to register again to be used.
			</ConfirmModal>
		</div>
	);
}

function ActivityCard({ everyone }: { everyone: boolean }) {
	const activity = useMcpActivity();
	const columns: Column<McpActivity>[] = [
		{
			key: 'at',
			header: 'When',
			cell: (a) => <span title={formatDateTime(a.at)}>{timeAgo(a.at)}</span>,
		},
		{
			key: 'what',
			header: 'What',
			cell: (a) => (
				<div className="min-w-0">
					<span className="block text-t1">{toolLabel(a.tool)}</span>
					{!a.ok && <small className="text-t3">{a.message}</small>}
				</div>
			),
		},
		{ key: 'app', header: 'App', cell: (a) => a.app?.name || <span className="text-t3">—</span> },
		{
			key: 'who',
			header: everyone ? 'Who' : 'Agent',
			cell: (a) => (
				<div className="min-w-0">
					<span className="block">{a.client}</span>
					{everyone && <small className="text-t3">{a.user}</small>}
				</div>
			),
		},
		{
			key: 'ok',
			header: '',
			align: 'right',
			cell: (a) =>
				a.ok ? (
					<Badge tone="green">Done</Badge>
				) : (
					<Badge tone={a.status === 403 || a.status === 429 ? 'amber' : 'red'}>Refused</Badge>
				),
		},
	];
	return (
		<div className="space-y-2">
			<h3 className="font-semibold text-t1">Recent activity</h3>
			<Table
				columns={columns}
				rows={activity.data}
				rowKey={(a) => a.id}
				loading={activity.isLoading}
				error={activity.error}
				onRetry={() => activity.refetch()}
				empty={<EmptyState title="Nothing yet">Each step a connected agent takes is listed here.</EmptyState>}
			/>
		</div>
	);
}

export function ConnectedAgentsTab() {
	const status = useMcpStatus();
	if (status.isLoading) return <SettingsSkeleton />;
	if (status.error) return <ErrorState error={status.error} onRetry={() => status.refetch()} />;
	const s = status.data!;
	return (
		<div className="space-y-6">
			{!s.enabled && (
				<Banner>
					<Icon name="alert" /> Agents can't connect yet: set <code className="mono">AGENT_MODE_MCP_ENABLED=True</code>{' '}
					in the platform's environment and restart it.
				</Banner>
			)}
			{s.enabled && <HowToConnect url={s.endpoint_url} />}
			<ConnectionsCard />
			{s.is_superadmin && <ClientsCard />}
			<ActivityCard everyone={s.is_superadmin} />
		</div>
	);
}

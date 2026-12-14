import { useState } from 'react';

import { useApiMutation } from '@/api/hooks';

import {
	createApiKey,
	disconnectClient,
	mcpKeys,
	removeClient,
	revokeApiKey,
	rotateApiKey,
	useMcpApiKeys,
	useMcpActivity,
	useMcpClients,
	useMcpConnections,
	useMcpStatus,
	type McpActivity,
	type McpApiKey,
	type McpAppMode,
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
	Checkbox,
	CodeBlock,
	ConfirmModal,
	EmptyState,
	ErrorState,
	Field,
	FieldGroup,
	Icon,
	Input,
	Modal,
	Select,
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

const APP_MODE_LABELS: Record<McpAppMode, string> = {
	own: 'Only apps it creates',
	selected: 'Apps it creates + selected apps',
	all: 'Every app its user can open',
};

function CreateKeyModal({
	open,
	onOpenChange,
	scopes,
	onCreated,
}: {
	open: boolean;
	onOpenChange: (open: boolean) => void;
	scopes: { value: string; label: string }[];
	onCreated: (secret: string, name: string) => void;
}) {
	const options = useMcpApiKeys(open);
	const [name, setName] = useState('');
	const [user, setUser] = useState('');
	const [mode, setMode] = useState<McpAppMode>('own');
	const [apps, setApps] = useState<string[]>([]);
	const [picked, setPicked] = useState<string[] | null>(null);
	const [days, setDays] = useState('');

	const chosenScopes = picked ?? scopes.map((s) => s.value);
	const toggle = (list: string[], v: string) =>
		list.includes(v) ? list.filter((x) => x !== v) : [...list, v];

	const create = useApiMutation({
		fn: () =>
			createApiKey({
				name: name.trim(),
				service_user: user,
				scopes: chosenScopes,
				app_mode: mode,
				app_uuids: mode === 'selected' ? apps : [],
				expires_in_days: days ? Number(days) : undefined,
			}),
		invalidate: [mcpKeys.apiKeys],
		onSuccess: (r) => {
			onCreated(r.secret, r.key.name);
			setName('');
			setUser('');
			setMode('own');
			setApps([]);
			setPicked(null);
			setDays('');
			onOpenChange(false);
		},
	});
	const ready =
		!!name.trim() &&
		!!user &&
		chosenScopes.length > 0 &&
		(mode !== 'selected' || apps.length > 0) &&
		(!days || Number(days) > 0);

	return (
		<Modal
			open={open}
			onOpenChange={onOpenChange}
			large
			title="Create an API key"
			subtitle="For a Slack bot or another server-side agent. The key acts as the user you pick."
			footer={
				<>
					<Button onClick={() => onOpenChange(false)} disabled={create.isPending}>
						Cancel
					</Button>
					<Button
						variant="primary"
						icon="plus"
						disabled={!ready}
						loading={create.isPending}
						onClick={() => create.mutate()}
					>
						Create key
					</Button>
				</>
			}
		>
			<div className="grid gap-4">
				<Field label="Name">
					{(p) => (
						<Input
							{...p}
							autoFocus
							value={name}
							placeholder="e.g. Slack bot"
							onChange={(e) => setName(e.target.value)}
						/>
					)}
				</Field>
				<Field
					label="Acts as"
					hint="Use a dedicated service user, not a person or a super admin: it decides what the key can open."
				>
					{(p) => (
						<Select {...p} value={user} onChange={(e) => setUser(e.target.value)}>
							<option value="">Choose a platform user…</option>
							{options.data?.service_users.map((u) => (
								<option key={u.email} value={u.email}>
									{u.email}
									{u.is_superadmin ? ' (super admin)' : ''}
								</option>
							))}
						</Select>
					)}
				</Field>
				<FieldGroup label="Which apps can it see?">
					<Select value={mode} onChange={(e) => setMode(e.target.value as McpAppMode)}>
						{(Object.keys(APP_MODE_LABELS) as McpAppMode[]).map((m) => (
							<option key={m} value={m}>
								{APP_MODE_LABELS[m]}
							</option>
						))}
					</Select>
					{mode === 'selected' && (
						<div className="mt-2 max-h-40 overflow-auto rounded-md border border-border p-2">
							{options.data?.apps.map((a) => (
								<Checkbox
									key={a.uuid}
									label={a.name}
									checked={apps.includes(a.uuid)}
									onChange={() => setApps(toggle(apps, a.uuid))}
								/>
							))}
						</div>
					)}
					{mode === 'all' && (
						<Banner>
							<Icon name="alert" /> It can see and change every app that user can open, including ones other
							agents built.
						</Banner>
					)}
				</FieldGroup>
				<FieldGroup label="What may it do?">
					{scopes.map((s) => (
						<Checkbox
							key={s.value}
							label={<span className="mono">{s.value}</span>}
							hint={s.label}
							checked={chosenScopes.includes(s.value)}
							onChange={() => setPicked(toggle(chosenScopes, s.value))}
						/>
					))}
				</FieldGroup>
				<Field label="Expires after (days)" hint="Leave empty for a key that doesn't expire.">
					{(p) => (
						<Input
							{...p}
							type="number"
							min={1}
							value={days}
							onChange={(e) => setDays(e.target.value)}
						/>
					)}
				</Field>
			</div>
		</Modal>
	);
}

function ApiKeysCard({ scopes }: { scopes: { value: string; label: string }[] }) {
	const keys = useMcpApiKeys(true);
	const [creating, setCreating] = useState(false);
	const [revealed, setRevealed] = useState<{ secret: string; name: string } | null>(null);
	const [revoking, setRevoking] = useState<McpApiKey | null>(null);
	const revoke = useApiMutation({
		fn: (k: McpApiKey) => revokeApiKey(k.id),
		invalidate: [mcpKeys.apiKeys],
		success: (_r, k) => `${k.name} revoked`,
		onSuccess: () => setRevoking(null),
	});
	const rotate = useApiMutation({
		fn: (k: McpApiKey) => rotateApiKey(k.id),
		invalidate: [mcpKeys.apiKeys],
		onSuccess: (r) => setRevealed({ secret: r.secret, name: r.key.name }),
	});

	const columns: Column<McpApiKey>[] = [
		{
			key: 'name',
			header: 'Key',
			cell: (k) => (
				<div className="min-w-0">
					<b className="block text-t1">{k.name}</b>
					<small className="mono text-t3">{k.key_hint}</small>
				</div>
			),
		},
		{
			key: 'user',
			header: 'Acts as',
			cell: (k) => <span className="break-all">{k.service_user}</span>,
		},
		{
			key: 'apps',
			header: 'Apps',
			cell: (k) => (
				<div>
					<span className="block">{APP_MODE_LABELS[k.app_mode]}</span>
					{k.apps.length > 0 && <small className="text-t3">{k.apps.map((a) => a.name).join(', ')}</small>}
				</div>
			),
		},
		{
			key: 'state',
			header: 'Status',
			cell: (k) => (
				<div>
					<Badge tone={k.state === 'active' ? 'green' : 'gray'} dot={k.state === 'active'}>
						{k.state}
					</Badge>
					{k.expires_at && k.state === 'active' && (
						<small className="block text-t3">expires {formatDateTime(k.expires_at)}</small>
					)}
				</div>
			),
		},
		{
			key: 'used',
			header: 'Last used',
			cell: (k) =>
				k.last_used_at ? (
					<span title={formatDateTime(k.last_used_at)}>{timeAgo(k.last_used_at)}</span>
				) : (
					<span className="text-t3">Never</span>
				),
		},
		{
			key: 'actions',
			header: '',
			align: 'right',
			cell: (k) =>
				k.state === 'revoked' ? null : (
					<div className="flex justify-end gap-1.5">
						<Button size="sm" loading={rotate.isPending && rotate.variables?.id === k.id} onClick={() => rotate.mutate(k)}>
							Rotate
						</Button>
						<Button size="sm" variant="danger" onClick={() => setRevoking(k)}>
							Revoke
						</Button>
					</div>
				),
		},
	];

	return (
		<div className="space-y-2">
			<div className="flex items-center justify-between">
				<h3 className="font-semibold text-t1">API keys</h3>
				<Button size="sm" variant="primary" icon="plus" onClick={() => setCreating(true)}>
					Create key
				</Button>
			</div>
			<p className="text-t3">
				For agents with no person behind them, such as a Slack bot. Send the key as{' '}
				<code className="mono">Authorization: Bearer zk_…</code> to the address above.
			</p>
			<Table
				columns={columns}
				rows={keys.data?.keys}
				rowKey={(k) => k.id}
				loading={keys.isLoading}
				error={keys.error}
				onRetry={() => keys.refetch()}
				empty={<EmptyState title="No API keys">Create one for a bot that should build apps on its own.</EmptyState>}
			/>
			<CreateKeyModal
				open={creating}
				onOpenChange={setCreating}
				scopes={scopes}
				onCreated={(secret, name) => setRevealed({ secret, name })}
			/>
			<Modal
				open={!!revealed}
				onOpenChange={(o) => !o && setRevealed(null)}
				title={`Copy the key for ${revealed?.name ?? ''}`}
				subtitle="This is the only time the full key is shown."
				footer={<Button variant="primary" onClick={() => setRevealed(null)}>Done</Button>}
			>
				<div className="space-y-3">
					<div className="flex items-center gap-2">
						<code className="mono min-w-0 flex-1 break-all rounded-md border border-border bg-bg px-2 py-1.5 text-[12px] text-t1">
							{revealed?.secret}
						</code>
						<Button size="sm" icon="copy" onClick={() => revealed && copy(revealed.secret)}>
							Copy
						</Button>
					</div>
					<p className="text-t3">
						Keep it in the bot's secret store, never in a prompt or a channel. If it leaks, revoke it
						here. A rotated key's old version keeps working until you revoke it.
					</p>
				</div>
			</Modal>
			<ConfirmModal
				open={!!revoking}
				onOpenChange={(o) => !o && setRevoking(null)}
				title={`Revoke ${revoking?.name ?? ''}?`}
				confirmLabel="Revoke key"
				danger
				loading={revoke.isPending}
				onConfirm={() => revoking && revoke.mutate(revoking)}
			>
				Anything using this key stops working right away. Apps it built stay as they are.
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
			{s.is_superadmin && <ApiKeysCard scopes={s.scopes} />}
			{s.is_superadmin && <ClientsCard />}
			<ActivityCard everyone={s.is_superadmin} />
		</div>
	);
}

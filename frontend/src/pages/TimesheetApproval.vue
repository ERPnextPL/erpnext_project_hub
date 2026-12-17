<script setup>
import { computed, nextTick, onBeforeUnmount, onMounted, reactive, ref, watch } from "vue";
import {
	AlertCircle,
	Briefcase,
	CheckCircle2,
	ChevronRight,
	ClipboardCheck,
	ExternalLink,
	Filter,
	RefreshCw,
	Search,
	UserRound,
	X,
} from "lucide-vue-next";
import OutlinerNav from "../components/OutlinerNav.vue";
import BackToDeskButton from "../components/BackToDeskButton.vue";
import { useTimesheetApprovalStore } from "../stores/timesheetApprovalStore";
import { decideEach } from "../utils/timesheetApproval";
import { translate } from "../utils/translation";

const store = useTimesheetApprovalStore();
const filters = reactive({ search: "", project: "", employee: "", start_date: "", end_date: "" });
const selectedNames = ref([]);
const selectedItem = ref(null);
// approver's billable choice per time entry of the open timesheet
const billableChoice = reactive({});
const billableSaving = ref(false);
const rejectDialogOpen = ref(false);
const rejectReason = ref("");
const rejectTargets = ref([]);
const rejectError = ref("");
const actionLoading = ref(false);
// whether the list on screen is narrowed by filters (typed ones count once applied)
const filtered = ref(false);
let skipAutomaticFilterRefresh = false;
// "pending": hours to decide on; "rejected": what was sent back, read-only
const tab = ref("pending");
const isRejected = computed(() => tab.value === "rejected");
const failures = ref([]);
const attempted = ref(0);
const failurePanel = ref(null);

const locale = computed(
	() => window.frappe?.boot?.lang || window.lang || navigator.language || "en-US"
);
const numberFormatter = computed(
	() => new Intl.NumberFormat(locale.value, { maximumFractionDigits: 2 })
);

const groupedItems = computed(() => {
	const groups = new Map();
	store.items.forEach((item) => {
		const key = item.projects.length === 1 ? item.projects[0].name : "__multiple__";
		const label = item.projects.length === 1 ? item.projects[0].label : translate("Multiple projects");
		if (!groups.has(key)) groups.set(key, { key, label, items: [] });
		groups.get(key).items.push(item);
	});
	return [...groups.values()];
});

function formatHours(value) {
	return numberFormatter.value.format(Number(value) || 0);
}

function formatDate(value) {
	if (!value) return "—";
	const date = new Date(`${value}T00:00:00`);
	return new Intl.DateTimeFormat(locale.value, { day: "2-digit", month: "short" }).format(date);
}

function formatDateTime(value) {
	if (!value) return "—";
	const date = new Date(String(value).replace(" ", "T"));
	return new Intl.DateTimeFormat(locale.value, {
		day: "2-digit",
		month: "short",
		hour: "2-digit",
		minute: "2-digit",
	}).format(date);
}

function formatPeriod(item) {
	const start = formatDate(item.start_date);
	const end = formatDate(item.end_date);
	return start === end ? start : `${start} – ${end}`;
}

function projectNames(item) {
	return item.projects.map((project) => project.label).join(", ");
}

function refresh() {
	selectedNames.value = [];
	selectedItem.value = null;
	filtered.value = Object.values(filters).some(Boolean);
	return store.fetchQueue({ ...filters, state: tab.value });
}

watch(
	() => [filters.project, filters.employee, filters.start_date, filters.end_date],
	() => {
		if (!skipAutomaticFilterRefresh) refresh();
	}
);

function switchTab(name) {
	if (tab.value === name) return;
	tab.value = name;
	return refresh();
}

function daysSince(value) {
	if (!value) return null;
	const days = Math.floor((Date.now() - new Date(String(value).replace(" ", "T")).getTime()) / 86400000);
	return Math.max(days, 0);
}

async function resetFilters() {
	skipAutomaticFilterRefresh = true;
	Object.assign(filters, { search: "", project: "", employee: "", start_date: "", end_date: "" });
	// Let the queued watcher observe the reset without starting its own request.
	await nextTick();
	skipAutomaticFilterRefresh = false;
	return refresh();
}

function toggleSelected(name) {
	selectedNames.value = selectedNames.value.includes(name)
		? selectedNames.value.filter((item) => item !== name)
		: [...selectedNames.value, name];
}

function openDetails(item) {
	selectedItem.value = item;
	Object.keys(billableChoice).forEach((key) => delete billableChoice[key]);
	item.entries.forEach((entry) => {
		billableChoice[entry.name] = Boolean(Number(entry.is_billable));
	});
}

const detailBillableHours = computed(() =>
	(selectedItem.value?.entries || []).reduce(
		(sum, entry) => sum + (billableChoice[entry.name] ? Number(entry.hours) || 0 : 0),
		0
	)
);

function detailBillablePayload() {
	return Object.fromEntries(
		Object.entries(billableChoice).map(([name, checked]) => [name, checked ? 1 : 0])
	);
}

function resetBillableChoice(item) {
	Object.keys(billableChoice).forEach((key) => delete billableChoice[key]);
	item.entries.forEach((entry) => {
		billableChoice[entry.name] = Boolean(Number(entry.is_billable));
	});
}

// Store the billable flags on the timesheet right away (it stays pending), so leaving
// the panel without deciding does not lose them.
async function applyBillable(item, flags) {
	const result = await store.setBillable(item.name, flags);
	item.entries.forEach((entry) => {
		if (entry.name in result.entries) entry.is_billable = result.entries[entry.name];
	});
	item.billable_hours = result.billable_hours;
}

async function saveDetailBillable(flags) {
	const item = selectedItem.value;
	if (!item) return;
	billableSaving.value = true;
	try {
		await applyBillable(item, flags);
	} catch (error) {
		frappe.show_alert({ message: error.message, indicator: "red" });
	} finally {
		billableSaving.value = false;
		// show what is really stored, also after a failure
		if (selectedItem.value === item) resetBillableChoice(item);
	}
}

function setEntryBillable(entry, checked) {
	billableChoice[entry.name] = checked;
	return saveDetailBillable({ [entry.name]: checked ? 1 : 0 });
}

function setAllBillable(value) {
	const entries = selectedItem.value?.entries || [];
	entries.forEach((entry) => {
		billableChoice[entry.name] = value;
	});
	return saveDetailBillable(Object.fromEntries(entries.map((entry) => [entry.name, value ? 1 : 0])));
}

// Mark every entry of the selected timesheets (not the ones that were not sent yet).
async function setSelectedBillable(value = true) {
	if (!selectedNames.value.length || actionLoading.value) return;
	actionLoading.value = true;
	failures.value = [];
	const names = [...selectedNames.value];
	const labels = new Map(names.map((name) => [name, describe(name)]));
	try {
		const { done, failed } = await decideEach(names, (name) => {
			const item = store.items.find((entry) => entry.name === name);
			if (!item) return Promise.reject(new Error(translate("Timesheet not found")));
			return applyBillable(item, Object.fromEntries(item.entries.map((entry) => [entry.name, value ? 1 : 0])));
		});
		if (done.length) {
			frappe.show_alert({
				message: value ? translate("Entries marked as billable") : translate("Billable mark cleared"),
				indicator: "green",
			});
		}
		attempted.value = names.length;
		failures.value = failed.map((failure) => ({ ...failure, label: labels.get(failure.name) }));
	} finally {
		actionLoading.value = false;
	}
}

watch(selectedItem, (item) => {
	if (!item) return;
	item.entries.forEach((entry) => {
		if (!(entry.name in billableChoice)) billableChoice[entry.name] = Boolean(Number(entry.is_billable));
	});
});

function closeDetails() {
	Object.keys(billableChoice).forEach((key) => delete billableChoice[key]);
	selectedItem.value = null;
}

function describe(name) {
	const item = store.items.find((entry) => entry.name === name);
	if (!item) return name;
	const employee = item.employee_name || item.employee || translate("Unknown employee");
	return `${employee} · ${formatPeriod(item)} · ${formatHours(item.total_hours)} h (${name})`;
}

// Approve or reject each timesheet, reload the queue and list those that failed.
async function decide(names, action, successMessage, indicator) {
	actionLoading.value = true;
	failures.value = [];
	// read the descriptions before the reload takes decided timesheets off the list
	const labels = new Map(names.map((name) => [name, describe(name)]));
	try {
		const { done, failed } = await decideEach(names, action);
		if (done.length) frappe.show_alert({ message: successMessage, indicator });
		await refresh();
		attempted.value = names.length;
		failures.value = failed.map((failure) => ({ ...failure, label: labels.get(failure.name) }));
		if (failed.length) {
			await nextTick();
			failurePanel.value?.scrollIntoView({ block: "center" });
		}
		return done;
	} finally {
		actionLoading.value = false;
	}
}

async function approve(names, billable = null) {
	if (!names.length || actionLoading.value) return;
	const hours = names.reduce((sum, name) => {
		const item = store.items.find((entry) => entry.name === name);
		return sum + (Number(item?.total_hours) || 0);
	}, 0);
	const question =
		names.length === 1
			? translate("Approve this timesheet ({0} h)?", [formatHours(hours)])
			: translate("Approve {0} timesheets ({1} h)?", [names.length, formatHours(hours)]);
	if (!confirm(question)) return;

	await decide(names, (name) => store.approve(name, billable), translate("Timesheets approved"), "green");
}

function openRejectDialog(names) {
	if (!names.length || actionLoading.value) return;
	rejectTargets.value = [...names];
	rejectReason.value = "";
	rejectError.value = "";
	rejectDialogOpen.value = true;
}

async function confirmReject() {
	const reason = rejectReason.value.trim();
	if (!reason || actionLoading.value) return;

	const done = await decide(
		rejectTargets.value,
		(name) => store.reject(name, reason),
		translate("Timesheets rejected"),
		"orange"
	);
	// When nothing was rejected the dialog stays, so the typed reason is not lost, and
	// says why: it covers the list of failures behind it.
	if (done.length) rejectDialogOpen.value = false;
	else rejectError.value = failures.value[0]?.message || "";
}

function closeOnEscape(event) {
	if (event.key !== "Escape" || actionLoading.value) return;
	if (rejectDialogOpen.value) rejectDialogOpen.value = false;
	else closeDetails();
}

onMounted(() => {
	window.addEventListener("keydown", closeOnEscape);
	store.fetchQueue();
});
onBeforeUnmount(() => window.removeEventListener("keydown", closeOnEscape));
</script>

<template>
	<div class="min-h-screen bg-slate-50 text-slate-900">
		<header class="sticky top-0 z-20 border-b border-slate-200 bg-white/95 backdrop-blur">
			<div class="flex h-16 items-center justify-between gap-3 px-4 sm:px-6 lg:px-8">
				<div class="flex shrink-0 items-center gap-3">
					<div class="flex h-10 w-10 shrink-0 items-center justify-center rounded-xl bg-orange-100 text-orange-600">
						<ClipboardCheck class="h-5 w-5" />
					</div>
					<!-- on a phone the navigation button next to it already names the page -->
					<div class="max-sm:sr-only">
						<h1 class="whitespace-nowrap text-lg font-semibold text-slate-900">{{ translate("Approve Hours") }}</h1>
						<p class="text-xs text-slate-500 max-[1599px]:hidden">{{ translate("Review your project's pending hours") }}</p>
					</div>
				</div>
				<div class="flex min-w-0 items-center justify-end gap-2">
					<button
						type="button"
						class="shrink-0 rounded-lg p-2 text-slate-500 hover:bg-slate-100 hover:text-slate-800 disabled:opacity-50"
						:disabled="store.loading"
						:title="translate('Refresh')"
						@click="refresh"
					>
						<RefreshCw class="h-4 w-4" :class="store.loading ? 'animate-spin' : ''" />
					</button>
					<OutlinerNav />
				</div>
			</div>
		</header>

		<main class="mx-auto max-w-7xl space-y-5 px-4 py-6 sm:px-6 lg:px-8">
			<div class="flex gap-1 border-b border-slate-200" role="tablist">
				<button v-for="entry in [{ key: 'pending', label: translate('To approve'), count: store.counts.pending }, { key: 'rejected', label: translate('Rejected'), count: store.counts.rejected }]" :key="entry.key" type="button" role="tab" :aria-selected="tab === entry.key" class="-mb-px flex items-center gap-2 border-b-2 px-4 py-2 text-sm font-semibold transition" :class="tab === entry.key ? 'border-orange-600 text-orange-700' : 'border-transparent text-slate-500 hover:text-slate-800'" @click="switchTab(entry.key)">
					{{ entry.label }}<span class="rounded-full bg-slate-200 px-2 py-0.5 text-xs text-slate-600">{{ entry.count }}</span>
				</button>
			</div>

			<div class="grid gap-3 sm:grid-cols-3">
				<div class="rounded-2xl border border-orange-200 bg-orange-50 p-4">
					<p class="text-xs font-semibold uppercase tracking-wide text-orange-700">{{ isRejected ? translate("Rejected") : translate("To review") }}</p>
					<p class="mt-1 text-3xl font-bold text-orange-950">{{ store.total }}</p>
					<p class="text-xs text-orange-700">{{ translate("Number of timesheets") }}</p>
				</div>
				<div class="rounded-2xl border border-blue-200 bg-blue-50 p-4">
					<p class="text-xs font-semibold uppercase tracking-wide text-blue-700">{{ isRejected ? translate("Hours sent back") : translate("Hours waiting") }}</p>
					<p class="mt-1 text-3xl font-bold text-blue-950">{{ formatHours(store.totalHours) }}</p>
					<p class="text-xs text-blue-700">{{ translate("hours in total") }}</p>
				</div>
				<div v-if="!isRejected" class="rounded-2xl border border-slate-200 bg-white p-4">
					<p class="text-xs font-semibold uppercase tracking-wide text-slate-500">{{ translate("Selected timesheets") }}</p>
					<p class="mt-1 text-3xl font-bold text-slate-900">{{ selectedNames.length }}</p>
					<p class="text-xs text-slate-500">{{ translate("Number of timesheets") }}</p>
				</div>
			</div>

			<section class="rounded-2xl border border-slate-200 bg-white p-4 shadow-sm">
				<div class="mb-3 flex flex-wrap items-center justify-between gap-2">
					<div class="flex items-center gap-2 text-sm font-semibold text-slate-800">
					<Filter class="h-4 w-4 text-slate-500" />
					{{ translate("Find timesheets") }}
					</div>
					<span v-if="store.loading" class="text-xs font-medium text-orange-600">{{ translate("Updating results...") }}</span>
					<span v-else class="text-xs text-slate-500">{{ translate("Filters update automatically") }}</span>
				</div>
				<div class="grid gap-3 md:grid-cols-5">
					<label class="relative md:col-span-2">
						<span class="sr-only">{{ translate("Search employee, project or task") }}</span>
						<Search class="pointer-events-none absolute left-3 top-2.5 h-4 w-4 text-slate-400" />
						<input v-model="filters.search" class="hub-input !pl-9" :placeholder="translate('Search employee, project or task')" @keyup.enter="refresh" />
					</label>
					<label class="filter-field">
						<span>{{ translate("Project") }}</span>
						<select v-model="filters.project" class="hub-input">
						<option value="">{{ translate("All projects") }}</option>
						<option v-for="project in store.projects" :key="project.name" :value="project.name">{{ project.label }}</option>
						</select>
					</label>
					<label class="filter-field">
						<span>{{ translate("Employee") }}</span>
						<select v-model="filters.employee" class="hub-input">
						<option value="">{{ translate("All employees") }}</option>
						<option v-for="employee in store.employees" :key="employee.name" :value="employee.name">{{ employee.label }}</option>
						</select>
					</label>
					<div class="grid grid-cols-2 gap-2">
						<label class="filter-field"><span>{{ translate("From") }}</span><input v-model="filters.start_date" type="date" class="hub-input min-w-0" :title="translate('From date')" /></label>
						<label class="filter-field"><span>{{ translate("To") }}</span><input v-model="filters.end_date" type="date" class="hub-input min-w-0" :title="translate('To date')" /></label>
					</div>
				</div>
				<div class="mt-3 flex flex-wrap items-center justify-between gap-2">
					<p class="text-xs text-slate-500">{{ translate("Press Enter to search by text") }}</p>
					<button type="button" class="hub-button-secondary" @click="resetFilters">{{ translate("Reset filters") }}</button>
				</div>
			</section>

			<div v-if="failures.length" ref="failurePanel" role="alert" class="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
				<div class="flex items-start justify-between gap-3">
					<p class="flex items-center gap-2 font-semibold">
						<AlertCircle class="h-4 w-4 shrink-0" />
						{{ translate("Not processed: {0} of {1}", [failures.length, attempted]) }}
					</p>
					<button type="button" class="rounded p-1 hover:bg-red-100" :aria-label="translate('Close')" @click="failures = []"><X class="h-4 w-4" /></button>
				</div>
				<ul class="mt-2 space-y-1">
					<li v-for="failure in failures" :key="failure.name" class="[overflow-wrap:anywhere]"><span class="font-medium">{{ failure.label }}</span>: {{ failure.message }}</li>
				</ul>
			</div>

			<p v-if="store.hasMore && !store.loading" class="rounded-xl border border-orange-200 bg-orange-50 p-3 text-sm text-orange-700">
				{{ translate("Showing {0} of {1} timesheets. Decide on these or narrow the filters to see the rest.", [store.items.length, store.total]) }}
			</p>

			<div v-if="store.error" class="flex items-center gap-2 rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
				<AlertCircle class="h-4 w-4 shrink-0" />
				{{ store.error }}
			</div>
			<div v-else-if="store.loading" class="rounded-2xl border border-slate-200 bg-white py-16 text-center text-sm text-slate-500">
				<RefreshCw class="mx-auto mb-3 h-6 w-6 animate-spin text-orange-500" />
				{{ translate("Loading approval queue...") }}
			</div>
			<div v-else-if="!store.items.length && filtered" class="rounded-2xl border border-slate-200 bg-white px-4 py-16 text-center">
				<Search class="mx-auto mb-3 h-10 w-10 text-slate-400" />
				<h2 class="font-semibold text-slate-900">{{ translate("No timesheets match these filters") }}</h2>
				<p class="mt-1 text-sm text-slate-500">{{ translate("Change the filters or reset them.") }}</p>
				<button type="button" class="hub-button-secondary mt-4" @click="resetFilters">{{ translate("Reset filters") }}</button>
			</div>
			<div v-else-if="!store.items.length" class="rounded-2xl border border-slate-200 bg-white py-16 text-center">
				<CheckCircle2 class="mx-auto mb-3 h-10 w-10 text-emerald-500" />
				<h2 class="font-semibold text-slate-900">{{ isRejected ? translate("Nothing rejected") : translate("All caught up") }}</h2>
				<p class="mt-1 text-sm text-slate-500">{{ isRejected ? translate("No rejected timesheets are waiting for a correction.") : translate("There are no timesheets waiting for your approval.") }}</p>
			</div>

			<section v-else-if="isRejected" class="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
				<div class="overflow-x-auto">
					<table class="w-full text-left text-sm">
						<thead class="border-b border-slate-100 text-xs uppercase tracking-wide text-slate-500">
							<tr>
								<th class="px-4 py-3">{{ translate("Employee") }}</th>
								<th class="px-3 py-3">{{ translate("Period") }}</th>
								<th class="px-3 py-3">{{ translate("Hours") }}</th>
								<th class="px-3 py-3">{{ translate("Rejection Reason") }}</th>
								<th class="px-3 py-3">{{ translate("Rejected by") }}</th>
								<th class="px-3 py-3">{{ translate("Waiting for correction") }}</th>
								<th class="w-12 px-3 py-3"></th>
							</tr>
						</thead>
						<tbody class="divide-y divide-slate-100">
							<tr v-for="item in store.items" :key="item.name" class="cursor-pointer hover:bg-orange-50/50" @click="openDetails(item)">
								<td class="px-4 py-4"><div class="flex items-center gap-2"><UserRound class="h-4 w-4 text-slate-400" /><span class="font-medium text-slate-800">{{ item.employee_name || item.employee || translate("Unknown employee") }}</span></div><p class="mt-1 text-xs text-slate-500">{{ projectNames(item) }}</p></td>
								<td class="px-3 py-4 text-slate-600">{{ formatPeriod(item) }}</td>
								<td class="px-3 py-4 font-semibold text-slate-900">{{ formatHours(item.total_hours) }} h</td>
								<td class="max-w-xs px-3 py-4 text-slate-700 [overflow-wrap:anywhere]"><span class="line-clamp-2">{{ item.rejection_reason || "—" }}</span></td>
								<td class="px-3 py-4 text-xs text-slate-500">{{ item.reviewed_by_name || "—" }}<br />{{ formatDateTime(item.reviewed_on) }}</td>
								<td class="px-3 py-4 text-slate-600">{{ daysSince(item.reviewed_on) === null ? "—" : translate("{0} d", [daysSince(item.reviewed_on)]) }}</td>
								<td class="px-3 py-4 text-right"><ChevronRight class="ml-auto h-4 w-4 text-slate-400" /></td>
							</tr>
						</tbody>
					</table>
				</div>
			</section>

			<section v-for="group in groupedItems" v-else :key="group.key" class="overflow-hidden rounded-2xl border border-slate-200 bg-white shadow-sm">
				<div class="flex items-center justify-between border-b border-slate-100 bg-slate-50 px-4 py-3">
					<div class="flex min-w-0 items-center gap-2">
						<Briefcase class="h-4 w-4 shrink-0 text-orange-500" />
						<h2 class="truncate text-sm font-semibold text-slate-800">{{ group.label }}</h2>
						<span class="rounded-full bg-slate-200 px-2 py-0.5 text-xs text-slate-600">{{ group.items.length }}</span>
					</div>
				</div>
				<div class="overflow-x-auto max-md:hidden">
					<table class="w-full text-left text-sm">
						<thead class="border-b border-slate-100 text-xs uppercase tracking-wide text-slate-500">
							<tr>
								<th class="w-12 px-4 py-3"><input type="checkbox" class="hub-checkbox" :checked="group.items.every((item) => selectedNames.includes(item.name))" @change="group.items.forEach((item) => selectedNames.includes(item.name) !== $event.target.checked && toggleSelected(item.name))" /></th>
								<th class="px-3 py-3">{{ translate("Employee") }}</th>
								<th class="px-3 py-3">{{ translate("Period") }}</th>
								<th class="px-3 py-3">{{ translate("Hours") }}</th>
								<th class="px-3 py-3">{{ translate("Billable") }}</th>
								<th class="px-3 py-3">{{ translate("Time entries") }}</th>
								<th class="px-3 py-3">{{ translate("Sent on") }}</th>
								<th class="w-12 px-3 py-3"></th>
							</tr>
						</thead>
						<tbody class="divide-y divide-slate-100">
							<tr v-for="item in group.items" :key="item.name" class="cursor-pointer hover:bg-orange-50/50" :class="selectedNames.includes(item.name) ? 'bg-orange-50' : ''" @click="openDetails(item)">
								<td class="px-4 py-4" @click.stop><input type="checkbox" class="hub-checkbox" :checked="selectedNames.includes(item.name)" @change="toggleSelected(item.name)" /></td>
								<td class="px-3 py-4"><div class="flex items-center gap-2"><UserRound class="h-4 w-4 text-slate-400" /><span class="font-medium text-slate-800">{{ item.employee_name || item.employee || translate("Unknown employee") }}</span></div></td>
								<td class="px-3 py-4 text-slate-600">{{ formatPeriod(item) }}</td>
								<td class="px-3 py-4 font-semibold text-slate-900">{{ formatHours(item.total_hours) }} h</td>
								<td class="px-3 py-4"><span class="rounded-full px-2 py-0.5 text-xs font-medium" :class="item.billable_hours > 0 ? 'bg-emerald-100 text-emerald-800' : 'bg-slate-100 text-slate-500'">{{ formatHours(item.billable_hours) }} h</span></td>
								<td class="px-3 py-4 text-slate-600">{{ item.entries.length }}</td>
								<td class="px-3 py-4 text-xs text-slate-500">{{ formatDateTime(item.approval_requested_on) }}</td>
								<td class="px-3 py-4 text-right"><ChevronRight class="ml-auto h-4 w-4 text-slate-400" /></td>
							</tr>
						</tbody>
					</table>
				</div>
				<div class="divide-y divide-slate-100 md:hidden">
					<button v-for="item in group.items" :key="item.name" type="button" class="flex w-full items-center gap-3 p-4 text-left hover:bg-orange-50/50" @click="openDetails(item)">
						<input type="checkbox" class="hub-checkbox" :checked="selectedNames.includes(item.name)" @click.stop @change="toggleSelected(item.name)" />
						<div class="min-w-0 flex-1"><p class="truncate font-medium text-slate-800">{{ item.employee_name || item.employee }}</p><p class="mt-1 text-xs text-slate-500">{{ formatPeriod(item) }} · {{ translate("Entries: {0}", [item.entries.length]) }} · {{ translate("Billable") }}: {{ formatHours(item.billable_hours) }} h</p></div>
						<div class="text-right"><p class="font-semibold text-slate-900">{{ formatHours(item.total_hours) }} h</p><p class="text-xs text-slate-500">{{ formatDateTime(item.approval_requested_on) }}</p></div>
						<ChevronRight class="h-4 w-4 shrink-0 text-slate-400" />
					</button>
				</div>
			</section>

			<div v-if="selectedNames.length && !isRejected" class="sticky bottom-4 z-10 flex flex-wrap items-center justify-between gap-3 rounded-2xl border border-slate-200 bg-white/95 p-3 pl-16 shadow-xl backdrop-blur">
				<span class="text-sm font-medium text-slate-700">{{ translate("Selected: {0}", [selectedNames.length]) }}</span>
				<div class="flex flex-wrap gap-2"><button type="button" class="hub-button-secondary" :disabled="actionLoading" @click="setSelectedBillable(true)">{{ translate("Mark billable") }}</button><button type="button" class="hub-button-secondary" :disabled="actionLoading" @click="openRejectDialog(selectedNames)">{{ translate("Reject") }}</button><button type="button" class="hub-button-primary" :disabled="actionLoading" @click="approve(selectedNames)">{{ translate("Approve selected") }}</button></div>
			</div>
		</main>

		<div v-if="selectedItem" class="fixed inset-0 z-40 bg-slate-900/30" @click="closeDetails">
			<aside class="absolute right-0 top-0 flex h-full w-full max-w-xl flex-col bg-white shadow-2xl" @click.stop>
				<div class="flex items-start justify-between border-b border-slate-200 p-5"><div><p class="text-xs font-semibold uppercase tracking-wide text-orange-600">{{ isRejected ? translate("Rejected") : translate("Pending approval") }}</p><h2 class="mt-1 text-lg font-semibold text-slate-900">{{ selectedItem.employee_name || selectedItem.employee }}</h2><p class="mt-1 text-sm text-slate-500">{{ projectNames(selectedItem) }} · {{ formatPeriod(selectedItem) }}</p></div><div class="flex shrink-0 items-center gap-1"><a :href="`/app/timesheet/${encodeURIComponent(selectedItem.name)}`" target="_blank" rel="noopener noreferrer" class="flex items-center gap-1 rounded-lg px-2 py-1.5 text-xs font-medium text-slate-500 hover:bg-slate-100 hover:text-slate-800" :title="translate('Open the timesheet in Desk')"><ExternalLink class="h-4 w-4" /><span class="max-sm:sr-only">{{ translate("Open in Desk") }}</span></a><button type="button" class="rounded-lg p-2 text-slate-500 hover:bg-slate-100" @click="closeDetails"><X class="h-5 w-5" /></button></div></div>
				<div class="flex-1 space-y-5 overflow-y-auto p-5"><div class="grid grid-cols-2 gap-3"><div class="rounded-xl bg-slate-50 p-3"><p class="text-xs text-slate-500">{{ translate("Total hours") }}</p><p class="mt-1 text-2xl font-bold text-slate-900">{{ formatHours(selectedItem.total_hours) }} h</p></div><div class="rounded-xl bg-slate-50 p-3"><p class="text-xs text-slate-500">{{ translate("Sent on") }}</p><p class="mt-1 text-sm font-semibold text-slate-900">{{ formatDateTime(selectedItem.approval_requested_on) }}</p></div></div><div v-if="isRejected" class="rounded-xl border border-red-200 bg-red-50 p-3 text-sm text-red-800"><p class="font-semibold">{{ translate("Rejected by {0} on {1}.", [selectedItem.reviewed_by_name || "—", formatDateTime(selectedItem.reviewed_on)]) }}</p><p class="mt-1 whitespace-pre-wrap [overflow-wrap:anywhere]"><b>{{ translate("Rejection Reason") }}:</b> {{ selectedItem.rejection_reason || "—" }}</p></div><div class="space-y-3"><div class="flex items-center justify-between gap-2"><h3 class="text-sm font-semibold text-slate-800">{{ translate("Time entries") }}</h3><div class="flex items-center gap-2 text-xs"><span class="text-slate-500">{{ translate("Billable") }}: {{ formatHours(detailBillableHours) }} h</span><button v-if="!isRejected" type="button" class="text-orange-600 hover:underline" @click="setAllBillable(true)" :disabled="billableSaving">{{ translate("Mark all billable") }}</button><button v-if="!isRejected" type="button" class="text-slate-500 hover:underline" @click="setAllBillable(false)" :disabled="billableSaving">{{ translate("Clear all") }}</button></div></div><div v-for="entry in selectedItem.entries" :key="entry.name" class="rounded-xl border border-slate-200 p-3"><div class="flex items-start justify-between gap-3"><div class="min-w-0 [overflow-wrap:anywhere]"><p class="font-medium text-slate-800">{{ entry.task_subject || translate("No task") }}</p><p class="mt-1 text-xs text-slate-500">{{ entry.project_name || translate("No project") }} · {{ entry.activity_type || translate("No activity") }}</p></div><span class="shrink-0 font-semibold text-slate-900">{{ formatHours(entry.hours) }} h</span></div><p class="mt-2 text-xs text-slate-500">{{ formatDateTime(entry.from_time) }} – {{ formatDateTime(entry.to_time) }}</p><label class="mt-2 flex cursor-pointer items-center gap-2 text-sm text-slate-700"><input type="checkbox" class="hub-checkbox" :checked="billableChoice[entry.name]" :disabled="billableSaving || isRejected" @change="setEntryBillable(entry, $event.target.checked)" />{{ translate("Billable") }}</label><p v-if="entry.description" class="mt-2 whitespace-pre-wrap text-sm text-slate-700 [overflow-wrap:anywhere]">{{ entry.description }}</p></div></div></div>
				<div v-if="!isRejected" class="flex gap-2 border-t border-slate-200 p-5"><button type="button" class="hub-button-secondary flex-1" :disabled="actionLoading" @click="openRejectDialog([selectedItem.name])">{{ translate("Reject") }}</button><button type="button" class="hub-button-primary flex-1" :disabled="actionLoading" @click="approve([selectedItem.name], detailBillablePayload())">{{ translate("Approve") }}</button></div>
			</aside>
		</div>

		<div v-if="rejectDialogOpen" class="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4">
			<div class="w-full max-w-md rounded-2xl bg-white p-5 shadow-2xl"><div class="flex items-center justify-between"><h2 class="text-lg font-semibold text-slate-900">{{ translate("Reject timesheet") }}</h2><button type="button" class="rounded-lg p-2 text-slate-500 hover:bg-slate-100" @click="rejectDialogOpen = false"><X class="h-5 w-5" /></button></div><p class="mt-2 text-sm text-slate-500">{{ translate("The employee will see this reason and can correct the hours.") }}</p><textarea v-model="rejectReason" rows="4" class="hub-input mt-4 resize-none" :placeholder="translate('Explain what needs to be corrected')"></textarea><p v-if="rejectError" role="alert" class="mt-2 text-sm text-red-700 [overflow-wrap:anywhere]">{{ rejectError }}</p><div class="mt-4 flex justify-end gap-2"><button type="button" class="hub-button-secondary" @click="rejectDialogOpen = false">{{ translate("Cancel") }}</button><button type="button" class="hub-button-danger" :disabled="!rejectReason.trim() || actionLoading" @click="confirmReject">{{ translate("Reject") }}</button></div></div>
		</div>
		<BackToDeskButton />
	</div>
</template>

<style scoped>
.hub-input {
	@apply w-full rounded-lg border border-slate-300 bg-white px-3 py-2 text-sm text-slate-800 outline-none transition focus:border-orange-500 focus:ring-2 focus:ring-orange-100;
}

.filter-field {
	@apply flex min-w-0 flex-col gap-1 text-xs font-medium text-slate-600;
}

/* Visible frame in light and dark; checked boxes take the orange accent. */
.hub-checkbox {
	@apply h-4 w-4 shrink-0 cursor-pointer rounded border-slate-400 text-orange-600 focus:ring-2 focus:ring-orange-500 focus:ring-offset-0 disabled:cursor-not-allowed disabled:opacity-50;
}

.hub-button-primary,
.hub-button-secondary,
.hub-button-danger {
	@apply rounded-lg px-3 py-2 text-sm font-semibold transition disabled:cursor-not-allowed disabled:opacity-50;
}

.hub-button-primary {
	@apply bg-orange-600 text-white hover:bg-orange-700;
}

.hub-button-secondary {
	@apply border border-slate-300 bg-white text-slate-700 hover:bg-slate-50;
}

.hub-button-danger {
	@apply bg-red-600 text-white hover:bg-red-700;
}
</style>

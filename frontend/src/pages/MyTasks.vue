<script setup>
import { ref, onMounted, watch, computed, nextTick } from "vue";
import { storeToRefs } from "pinia";
import { useRoute, useRouter } from "vue-router";
import { useMyTasksStore } from "../stores/myTasksStore";
import { useTaskDeepLink } from "../composables/useTaskDeepLink";
import { useDebounceFn } from "@vueuse/core";
import { readFilters, writeFilters } from "../utils/urlFilters";
import {
	CheckSquare,
	Search,
	Filter,
	X,
	RefreshCw,
	AlertCircle,
	LayoutList,
	LayoutGrid,
	Folder,
	Edit3,
} from "lucide-vue-next";
import OutlinerNav from "../components/OutlinerNav.vue";
import BackToDeskButton from "../components/BackToDeskButton.vue";
import MyTaskFilters from "../components/mytasks/MyTaskFilters.vue";
import MyTaskList from "../components/mytasks/MyTaskList.vue";
import MyTaskBoard from "../components/mytasks/MyTaskBoard.vue";
import TaskDetailPanel from "../components/TaskDetailPanel.vue";
import TimeLogModal from "../components/TimeLogModal.vue";
import BulkTaskEditPanel from "../components/BulkTaskEditPanel.vue";

const router = useRouter();
const route = useRoute();
const store = useMyTasksStore();
const { selectedTask } = storeToRefs(store);
const realWindow = typeof globalThis !== "undefined" ? globalThis.window : undefined;
const translate = (text, replacements) => {
	return typeof realWindow !== "undefined" && typeof realWindow.__ === "function"
		? realWindow.__(text, replacements)
		: text;
};

// Filter defaults - must mirror the shape of `filters` in myTasksStore.
const FILTER_DEFAULTS = {
	status: [],
	priority: [],
	project: null,
	dueFilter: null,
	search: "",
	sortBy: "default",
	sortOrder: "asc",
};

const DUE_FILTER_VALUES = ["today", "week", "overdue", "all"];
const SORT_BY_VALUES = ["default", "due_date", "priority", "modified", "subject", "project", "status"];

const showFilters = ref(false);
const searchInput = ref("");
const filtersHydrated = ref(false);
const suppressInitialSync = ref(false);
// Board is the default view; the last choice is remembered per browser, so anyone
// who prefers the list simply switches once and keeps it as their default.
const VIEW_MODE_KEY = "projectHub.myTasks.viewMode";
function loadViewMode() {
	try {
		const saved = localStorage.getItem(VIEW_MODE_KEY);
		return saved === "list" || saved === "board" ? saved : "board";
	} catch {
		return "board";
	}
}
const viewMode = ref(loadViewMode()); // 'board' or 'list'
watch(viewMode, (value) => {
	try {
		localStorage.setItem(VIEW_MODE_KEY, value);
	} catch {
		/* storage unavailable */
	}
});
const selectedTaskNames = ref([]);
const lastSelectedTaskName = ref(null);
const showBulkEdit = ref(false);
const bulkEditLoading = ref(false);

function toggleTaskSelection(taskName, event) {
	const visibleNames = store.tasks.map((task) => task.name);
	if (event?.shiftKey && lastSelectedTaskName.value) {
		const start = visibleNames.indexOf(lastSelectedTaskName.value);
		const end = visibleNames.indexOf(taskName);
		if (start !== -1 && end !== -1) {
			const range = visibleNames.slice(Math.min(start, end), Math.max(start, end) + 1);
			selectedTaskNames.value = [...new Set([...selectedTaskNames.value, ...range])];
			return;
		}
	}
	selectedTaskNames.value = selectedTaskNames.value.includes(taskName)
		? selectedTaskNames.value.filter((name) => name !== taskName)
		: [...selectedTaskNames.value, taskName];
	lastSelectedTaskName.value = taskName;
}

function toggleAllTaskSelection({ names, selected }) {
	selectedTaskNames.value = selected
		? [...new Set([...selectedTaskNames.value, ...names])]
		: selectedTaskNames.value.filter((name) => !names.includes(name));
}

async function applyBulkEdit(updates) {
	if (["Completed", "Cancelled"].includes(updates.status) && realWindow?.frappe?.confirm) {
		const confirmed = await new Promise((resolve) => frappe.confirm(translate("Apply this status to all selected tasks?"), () => resolve(true), () => resolve(false)));
		if (!confirmed) return;
	}
	bulkEditLoading.value = true;
	try {
		const result = await store.bulkUpdateTaskFields(selectedTaskNames.value, updates);
		if (!result) return;
		showBulkEdit.value = false;
		selectedTaskNames.value = [];
		await store.fetchTasks();
	} finally {
		bulkEditLoading.value = false;
	}
}

// Time log modal state
const showTimeLogModal = ref(false);
const selectedTaskForTimeLog = ref(null);

// Debounced search
const debouncedSearch = useDebounceFn((value) => {
	store.setFilter("search", value);
	store.fetchTasks();
}, 300);

watch(searchInput, (value) => {
	if (!filtersHydrated.value || suppressInitialSync.value) return;
	debouncedSearch(value);
});

// Mirror every filter change into the URL so a refresh - or a shared link -
// restores the same view.
const debouncedWriteFilters = useDebounceFn((value) => {
	writeFilters(router, route, value, FILTER_DEFAULTS);
}, 300);

watch(
	() => store.filters,
	(value) => {
		if (!filtersHydrated.value || suppressInitialSync.value) return;
		debouncedWriteFilters(value);
	},
	{ deep: true }
);

// Managers may look at another user's tasks; the choice lives in `?user=` so the
// view can be shared as a link.
const viewUserOptions = computed(() =>
	store.users.filter((user) => user.name !== store.sessionUser)
);
const viewedUserLabel = computed(() => {
	const user = store.users.find((entry) => entry.name === store.viewUser);
	return user?.full_name || store.viewUser;
});

async function changeViewUser(user) {
	// The bulk selection belongs to the previous employee's list: drop it so a
	// bulk edit cannot touch tasks that are no longer shown.
	selectedTaskNames.value = [];
	lastSelectedTaskName.value = null;
	showBulkEdit.value = false;
	const query = { ...(route.query || {}) };
	delete query.task;
	if (user && user !== store.sessionUser) {
		query.user = user;
	} else {
		delete query.user;
	}
	router.replace({ path: route.path, query, hash: route.hash });
	await store.setViewUser(user);
}

onMounted(async () => {
	await Promise.all([store.fetchMetadata(), store.fetchViewerContext()]);
	const requestedUser = Array.isArray(route.query.user) ? route.query.user[0] : route.query.user;
	store.viewUser = store.canViewOthers && requestedUser && requestedUser !== store.sessionUser ? requestedUser : null;
	if (requestedUser && !store.viewUser) {
		// Not a manager, or the link names yourself: drop the ignored parameter.
		const query = { ...(route.query || {}) };
		delete query.user;
		router.replace({ path: route.path, query, hash: route.hash });
	}
	await store.fetchProjects();
	const restoredFilters = readFilters(route, FILTER_DEFAULTS, {
		status: (value) => value.filter((status) => store.statuses.includes(status)),
		priority: (value) => value.filter((priority) => store.priorities.includes(priority)),
		dueFilter: (value) => (DUE_FILTER_VALUES.includes(value) ? value : null),
		sortBy: (value) => (SORT_BY_VALUES.includes(value) ? value : "default"),
		sortOrder: (value) => (value === "desc" ? "desc" : "asc"),
	});
	suppressInitialSync.value = true;
	store.filters = { ...store.filters, ...restoredFilters };
	searchInput.value = restoredFilters.search;
	filtersHydrated.value = true;
	await nextTick();
	suppressInitialSync.value = false;
	await store.fetchTasks();
});

function handleRetry() {
	store.fetchTasks();
}

async function handleDetailPanelClose() {
	store.clearSelection();
	await store.fetchTasks();
}

// Time log modal handlers
function openTimeLogModal(task) {
	selectedTaskForTimeLog.value = task;
	showTimeLogModal.value = true;
}

async function handleTimeLogSave(timelogData) {
	try {
		await store.createTimelog(timelogData);
		showTimeLogModal.value = false;
		selectedTaskForTimeLog.value = null;
		if (realWindow?.frappe) {
			frappe.show_alert({ message: translate("Time entry saved"), indicator: "green" });
		}
	} catch (error) {
		if (realWindow?.frappe) {
			frappe.show_alert({
				message: translate("Failed to save time entry"),
				indicator: "red",
			});
		}
	}
}

const isMobile = computed(() => {
	if (realWindow) {
		return realWindow.innerWidth < 768;
	}
	return false;
});

const detailPanelOpen = computed(() => !!store.selectedTask);

useTaskDeepLink({
	route,
	router,
	selectedTask,
	selectTask: store.selectTask,
	clearSelection: store.clearSelection,
	resolveTask: (taskName) => store.tasks.find((task) => task.name === taskName),
	loadTaskDetail: (taskName) => store.getTaskDetail(taskName),
});
</script>

<template>
	<div class="min-h-screen bg-gray-50">
		<!-- Header -->
			<header class="bg-white border-b border-gray-200 sticky top-0 z-20">
				<div class="w-full px-4 sm:px-6 lg:px-8">
					<div class="flex items-center justify-between h-16 gap-4">
						<div class="flex items-center gap-3 min-w-0">
							<CheckSquare class="w-6 h-6 text-blue-600 shrink-0" />
							<div class="flex items-center gap-2 min-w-0 flex-nowrap">
								<h1 class="text-xl font-semibold text-gray-900 whitespace-nowrap">
									{{ translate("My Tasks") }}
								</h1>
								<span
									v-if="store.total > 0"
									class="text-sm text-gray-500 bg-gray-100 px-2 py-0.5 rounded-full shrink-0"
								>
									{{ store.total }}
								</span>
							</div>
						</div>
						<div class="flex items-center gap-3 sm:gap-4 shrink-0">
							<label v-if="store.canViewOthers" class="flex items-center gap-2 text-sm text-gray-700">
								<span class="max-md:hidden">{{ translate("Employee") }}</span>
								<select
									:value="store.viewUser || ''"
									@change="changeViewUser($event.target.value || null)"
									class="h-9 rounded-lg border border-gray-300 bg-white px-2 text-sm text-gray-900 max-w-[200px]"
									:class="store.isViewingOther ? 'border-purple-500 ring-1 ring-purple-500' : ''"
									:aria-label="translate('Employee')"
								>
									<option value="">{{ translate("Me") }}</option>
									<option v-for="user in viewUserOptions" :key="user.name" :value="user.name">
										{{ user.full_name || user.name }}
									</option>
								</select>
							</label>
							<OutlinerNav />
						</div>
					</div>
				</div>
			</header>

		<div v-if="store.isViewingOther" class="bg-amber-50 border-b border-amber-200">
			<div class="w-full px-4 sm:px-6 lg:px-8 py-2 flex flex-wrap items-center justify-between gap-2 text-sm text-amber-900">
				<span>{{ translate("You are viewing the tasks of") }} <b>{{ viewedUserLabel }}</b></span>
				<button type="button" class="font-semibold underline" @click="changeViewUser(null)">
					{{ translate("Back to my tasks") }}
				</button>
			</div>
		</div>

		<!-- Toolbar -->
		<div class="bg-white border-b border-gray-200 sticky top-16 z-10">
			<div class="w-full px-4 sm:px-6 lg:px-8 py-3">
				<div class="flex flex-col sm:flex-row sm:items-center gap-3">
						<button v-if="selectedTaskNames.length" @click="showBulkEdit = true" class="flex items-center gap-2 rounded-lg bg-blue-600 px-3 py-2 text-sm text-white"><Edit3 class="h-4 w-4" />{{ translate("Bulk edit") }} ({{ selectedTaskNames.length }})</button>
					<!-- Search -->
					<div class="relative flex-1 max-w-md">
						<Search
							class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400"
						/>
						<input
							v-model="searchInput"
							type="text"
							:placeholder="translate('Search tasks...')"
							class="w-full pl-10 pr-4 py-2 text-sm border border-gray-300 rounded-lg focus:ring-2 focus:ring-blue-500 focus:border-blue-500"
						/>
						<button
							v-if="searchInput"
							@click="
								searchInput = '';
								store.setFilter('search', '');
								store.fetchTasks();
							"
							class="absolute right-3 top-1/2 -translate-y-1/2 text-gray-400 hover:text-gray-600"
						>
							<X class="w-4 h-4" />
						</button>
					</div>

					<!-- Project filter -->
					<div v-if="store.projects.length > 0" class="relative min-w-[160px] max-w-[220px]">
						<Folder class="absolute left-3 top-1/2 -translate-y-1/2 w-4 h-4 text-gray-400 pointer-events-none" />
						<select
							:value="store.filters.project || ''"
							@change="(e) => { store.setFilter('project', e.target.value || null); store.fetchTasks(); }"
							:aria-label="translate('Filter by project')"
							:class="[
								'w-full pl-9 pr-4 py-2 text-sm border rounded-lg appearance-none cursor-pointer focus:ring-2 focus:ring-blue-500 focus:border-blue-500 bg-white',
								store.filters.project ? 'border-blue-300 text-blue-700 bg-blue-50' : 'border-gray-300 text-gray-700'
							]"
						>
							<option value="">{{ translate('All projects') }}</option>
							<option
								v-for="project in store.projects"
								:key="project.name"
								:value="project.name"
							>{{ project.project_name }} ({{ project.task_count }})</option>
						</select>
					</div>

						<div class="flex items-center gap-2">
							<!-- Filter toggle -->
							<button
								@click="showFilters = !showFilters"
								:class="[
									'flex items-center gap-2 px-3 py-2 text-sm rounded-lg border transition-colors',
									showFilters || store.hasActiveFilters
										? 'bg-blue-50 border-blue-200 text-blue-700'
										: 'border-gray-300 text-gray-700 hover:bg-gray-50',
								]"
							>
								<Filter class="w-4 h-4" />
								<span class="hidden sm:inline">{{ translate("Filters") }}</span>
								<span
									v-if="store.hasActiveFilters"
									class="w-2 h-2 rounded-full bg-blue-600"
								></span>
							</button>

							<!-- View mode toggle -->
							<div
								class="flex items-center border border-gray-300 rounded-lg overflow-hidden"
								role="group"
								:aria-label="translate('View')"
							>
								<button
									@click="viewMode = 'board'"
									:aria-pressed="viewMode === 'board'"
									:class="[
										'p-2 transition-colors',
										viewMode === 'board'
											? 'bg-gray-100 text-gray-900'
											: 'text-gray-500 hover:bg-gray-50',
									]"
									:title="translate('Board view')"
									:aria-label="translate('Board view')"
								>
									<LayoutGrid class="w-4 h-4" />
								</button>
								<button
									@click="viewMode = 'list'"
									:aria-pressed="viewMode === 'list'"
									:class="[
										'p-2 transition-colors',
										viewMode === 'list'
											? 'bg-gray-100 text-gray-900'
											: 'text-gray-500 hover:bg-gray-50',
									]"
									:title="translate('List view')"
									:aria-label="translate('List view')"
								>
									<LayoutList class="w-4 h-4" />
								</button>
							</div>

							<!-- Refresh -->
							<button
								@click="store.fetchTasks()"
								:disabled="store.loading"
								class="p-2 text-gray-500 hover:text-gray-700 hover:bg-gray-100 rounded-lg transition-colors disabled:opacity-50"
								:title="translate('Refresh')"
							>
								<RefreshCw :class="['w-4 h-4', store.loading && 'animate-spin']" />
							</button>
						</div>
				</div>

				<!-- Filters panel -->
				<Transition name="slide-fade">
					<div v-if="showFilters" class="mt-4 pt-4 border-t border-gray-200">
						<MyTaskFilters />
					</div>
				</Transition>
			</div>
		</div>

		<!-- Content -->
		<main class="w-full px-4 sm:px-6 lg:px-8 py-6">
			<!-- Loading state -->
			<div v-if="store.loading && store.tasks.length === 0" class="space-y-4">
				<div
					v-for="i in 5"
					:key="i"
					class="bg-white rounded-lg border border-gray-200 p-4 animate-pulse"
				>
					<div class="flex items-center gap-4">
						<div class="w-5 h-5 bg-gray-200 rounded"></div>
						<div class="flex-1 space-y-2">
							<div class="h-4 bg-gray-200 rounded w-3/4"></div>
							<div class="h-3 bg-gray-200 rounded w-1/4"></div>
						</div>
						<div class="w-20 h-6 bg-gray-200 rounded"></div>
					</div>
				</div>
			</div>

			<!-- Error state -->
			<div
				v-else-if="store.error"
				class="text-center py-12 bg-white rounded-lg border border-red-200"
			>
				<AlertCircle class="w-12 h-12 text-red-400 mx-auto mb-4" />
				<h3 class="text-lg font-medium text-gray-900 mb-2">
					{{ translate("Task list failed to load") }}
				</h3>
				<p class="text-gray-500 mb-4">{{ store.error }}</p>
				<button
					@click="handleRetry"
					class="px-4 py-2 bg-blue-600 text-white rounded-lg hover:bg-blue-700 transition-colors"
				>
					{{ translate("Try again") }}
				</button>
			</div>

			<!-- Empty state -->
			<div
				v-else-if="!store.loading && store.tasks.length === 0"
				class="text-center py-12 bg-white rounded-lg border border-gray-200"
			>
				<CheckSquare class="w-12 h-12 text-gray-400 mx-auto mb-4" />
				<h3 class="text-lg font-medium text-gray-900 mb-2">
					{{
						store.hasActiveFilters
							? translate("No tasks match the filters")
							: translate("No tasks assigned yet")
					}}
				</h3>
				<p class="text-gray-500 mb-4">
					{{
						store.hasActiveFilters
							? translate("Try adjusting the search criteria")
							: store.isViewingOther
							? translate("{0} does not have any tasks assigned yet", [viewedUserLabel])
							: translate("You do not have any tasks assigned yet")
					}}
				</p>
					<div class="flex items-center justify-center gap-3">
						<button
							v-if="store.hasActiveFilters"
							@click="
								store.clearFilters();
								searchInput = '';
							"
							class="px-4 py-2 border border-gray-300 text-gray-700 rounded-lg hover:bg-gray-50 transition-colors"
						>
							{{ translate("Clear filters") }}
						</button>
					</div>
			</div>

			<!-- Board view -->
			<MyTaskBoard v-else-if="viewMode === 'board'" @log-time="openTimeLogModal" />

			<!-- Task list -->
			<MyTaskList v-else :on-open-time-log-modal="openTimeLogModal" :selected-task-names="selectedTaskNames" @toggle-select="toggleTaskSelection" @toggle-all="toggleAllTaskSelection" />
			</main>

			<!-- Task Detail Panel -->
			<Transition name="slide-over">
				<div v-if="detailPanelOpen" class="fixed inset-0 z-50 flex justify-end">
					<div class="absolute inset-0 bg-black/20" @click="handleDetailPanelClose"></div>
					<TaskDetailPanel
						:task="store.selectedTask"
						:select-task="store.selectTask"
						@close="handleDetailPanelClose"
						class="relative z-10"
					/>
				</div>
			</Transition>

		<!-- Time Log Modal -->
		<TimeLogModal
			v-if="showTimeLogModal && selectedTaskForTimeLog"
			:task="selectedTaskForTimeLog"
			:show="showTimeLogModal"
			@close="showTimeLogModal = false"
			@save="handleTimeLogSave"
		/>
		<BulkTaskEditPanel :open="showBulkEdit" :selected-count="selectedTaskNames.length" :statuses="store.statuses" :priorities="store.priorities" :users="store.users" :loading="bulkEditLoading" @close="showBulkEdit = false" @apply="applyBulkEdit" />

		<BackToDeskButton />
	</div>
</template>

<style scoped>
.slide-fade-enter-active {
	transition: all 0.3s ease-out;
}
.slide-fade-leave-active {
	transition: all 0.2s ease-in;
}
.slide-fade-enter-from,
.slide-fade-leave-to {
	opacity: 0;
	transform: translateY(-10px);
}

.slide-over-enter-active,
.slide-over-leave-active {
	transition: transform 0.3s ease;
}
.slide-over-enter-from,
.slide-over-leave-to {
	transform: translateX(100%);
}
</style>

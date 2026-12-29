<template>
	<PageHeader :breadcrumbs="breadcrumbs">
		<template #actions>
			<Button v-if="isStaff" variant="solid" @click="openNewExam">
				<template #prefix>
					<span class="lucide-plus size-4" />
				</template>
				{{ __('New test') }}
			</Button>
		</template>
	</PageHeader>

	<div class="p-5">
		<div v-if="errorMessage" class="text-base text-ink-red-3">
			{{ errorMessage }}
		</div>

		<template v-else-if="isStaff">
			<div v-if="!exams.length" class="text-base text-ink-gray-6">
				{{ __('No tests yet.') }}
			</div>
			<ul v-else class="divide-y">
				<li v-for="exam in exams" :key="exam.name">
					<router-link
						:to="{ name: 'ExamMarks', params: { examName: exam.name } }"
						class="flex items-center justify-between gap-3 py-3 hover:bg-surface-gray-1"
					>
						<div class="min-w-0">
							<div class="truncate text-base-medium text-ink-gray-9">
								{{ exam.title }}
							</div>
							<div class="text-sm text-ink-gray-6">
								{{ exam.batch_title }} · {{ formatDate(exam.exam_date) }}
							</div>
						</div>
						<Badge :theme="statusTheme[exam.status]">
							{{ __(exam.status) }}
						</Badge>
					</router-link>
				</li>
			</ul>
		</template>

		<template v-else-if="results">
			<div v-if="results.length" class="mb-4 flex flex-wrap gap-4">
				<router-link
					v-for="report in myReports"
					:key="report.batch"
					class="text-base text-ink-blue-3 hover:underline"
					:to="{
						name: 'ProgressReport',
						params: { batchName: report.batch, member: report.member },
					}"
				>
					{{ __('Progress report') }}: {{ report.title }}
				</router-link>
			</div>
			<div v-if="!results.length" class="text-base text-ink-gray-6">
				{{ __('No results yet.') }}
			</div>
			<div
				v-for="result in results"
				:key="result.exam"
				class="mb-4 max-w-xl rounded-8 border p-4"
			>
				<div class="flex items-baseline justify-between gap-3">
					<h2 class="text-base-medium text-ink-gray-9">{{ result.title }}</h2>
					<span class="text-sm text-ink-gray-6">
						{{ formatDate(result.exam_date) }}
					</span>
				</div>
				<div v-if="result.absent" class="mt-2 text-base text-ink-gray-6">
					{{ __('Absent') }}
				</div>
				<table v-else class="mt-2 w-full text-base">
					<tbody>
						<tr v-for="section in result.sections" :key="section.subject">
							<td class="py-1 text-ink-gray-7">{{ section.subject }}</td>
							<td class="py-1 text-end text-ink-gray-9">
								{{ markText(section) }}
							</td>
						</tr>
						<tr class="border-t">
							<td class="py-1 text-base-medium">{{ __('Total') }}</td>
							<td class="py-1 text-end text-base-medium">
								<template v-if="result.total !== null">
									{{ result.total }} / {{ result.out_of }} ({{
										result.percentage
									}}%)
								</template>
								<template v-else>–</template>
							</td>
						</tr>
					</tbody>
				</table>
				<div
					v-if="result.change !== null && result.change !== undefined"
					class="mt-2 text-sm text-ink-gray-6"
				>
					{{ __('Change from last monthly test') }}:
					{{ result.change > 0 ? '+' : '' }}{{ result.change }}
				</div>
			</div>
		</template>
	</div>

	<router-view />
</template>

<script setup lang="ts">
import { Badge, Button, createResource, dayjs, usePageMeta } from 'frappe-ui'
import { computed, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import PageHeader from '@/components/Layouts/pages/PageHeader.vue'
import { openFormRoute } from '@/composables/useFormRoute'
import { sessionStore } from '@/stores/session'
import { resourceErrorMessage } from '@/utils/resource'
import {
	markText,
	statusTheme,
	type ExamListRow,
	type ExamResult,
} from '@/utils/exams'

const route = useRoute()
const router = useRouter()
const { brand } = sessionStore()

const isStaff = ref(false)
const exams = ref<ExamListRow[]>([])
const results = ref<ExamResult[] | null>(null)
const errorMessage = ref('')

const myResults = createResource({
	url: 'lms.lms.exams.my_results',
	onSuccess: (data: ExamResult[]) => (results.value = data),
	onError: (error: unknown) =>
		(errorMessage.value = resourceErrorMessage(error)),
})

// One report per batch, named by its latest test.
const myReports = computed(() => [
	...new Map(
		[...(results.value ?? [])].reverse().map((r) => [r.batch, r])
	).values(),
])

// The server says who is staff: it refuses the list to everyone else.
const examList = createResource({
	url: 'lms.lms.exams.list_exams',
	onSuccess: (data: ExamListRow[]) => {
		isStaff.value = true
		exams.value = data
	},
	onError: (error: { exc_type?: string }) => {
		if (error?.exc_type === 'PermissionError') myResults.fetch()
		else errorMessage.value = resourceErrorMessage(error)
	},
})
examList.fetch()

// The create form is a child route, so this page stays mounted behind it.
watch(
	() => route.name,
	(name, previous) => {
		if (name === 'Exams' && previous === 'NewExam') examList.reload()
	}
)

const openNewExam = () => openFormRoute(router, { name: 'NewExam' })

const formatDate = (date: string) => dayjs(date).format('DD MMM YYYY')

const breadcrumbs = computed(() => [
	{ label: __('Tests'), route: { name: 'Exams' } },
])

usePageMeta(() => ({ title: __('Tests'), icon: brand.favicon }))
</script>

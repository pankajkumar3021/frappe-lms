<template>
	<PageHeader :breadcrumbs="breadcrumbs">
		<template #actions>
			<Button variant="solid" @click="print">{{ __('Print') }}</Button>
		</template>
	</PageHeader>

	<div v-if="errorMessage" class="p-5 text-base text-ink-red-3">
		{{ errorMessage }}
	</div>

	<div v-else-if="report" class="printable-report p-5">
		<h1 class="text-lg-semibold text-ink-gray-9">{{ report.member_name }}</h1>
		<p class="mb-4 text-base text-ink-gray-6">{{ report.batch_title }}</p>
		<div v-if="!report.results.length" class="text-base text-ink-gray-6">
			{{ __('No approved results yet.') }}
		</div>
		<div
			v-for="result in report.results"
			:key="result.exam"
			class="mb-4 max-w-xl break-inside-avoid rounded-8 border p-4"
		>
			<div class="flex items-baseline justify-between gap-3">
				<h2 class="text-base-medium text-ink-gray-9">{{ result.title }}</h2>
				<span class="text-sm text-ink-gray-6">
					{{ formatDate(result.exam_date) }}
				</span>
			</div>
			<table class="mt-2 w-full text-base">
				<tbody>
					<tr v-for="section in result.sections" :key="section.subject">
						<td class="py-1 text-ink-gray-7">{{ section.subject }}</td>
						<td class="py-1 text-end">
							{{ result.absent ? 'AB' : markText(section) }}
						</td>
					</tr>
					<tr class="border-t text-base-medium">
						<td class="py-1">{{ __('Total') }}</td>
						<td class="py-1 text-end">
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
			<div class="mt-2 flex gap-4 text-sm text-ink-gray-6">
				<span v-if="result.change !== null">
					{{ __('Change from last monthly test') }}:
					{{ result.change > 0 ? '+' : '' }}{{ result.change }}
				</span>
				<span v-if="result.rank">{{ __('Rank') }}: {{ result.rank }}</span>
			</div>
		</div>
	</div>
</template>

<script setup lang="ts">
import { Button, createResource, dayjs, usePageMeta } from 'frappe-ui'
import { computed, ref } from 'vue'
import PageHeader from '@/components/Layouts/pages/PageHeader.vue'
import { sessionStore } from '@/stores/session'
import { resourceErrorMessage } from '@/utils/resource'
import { handled, markText, type ExamResult } from '@/utils/exams'
import '@/styles/printReport.css'

type Report = {
	member_name: string
	batch_title: string
	results: ExamResult[]
}

const props = defineProps<{ batchName: string; member: string }>()
const { brand } = sessionStore()

const report = ref<Report | null>(null)
const errorMessage = ref('')

handled(
	createResource({
		url: 'lms.lms.exams.progress_report',
		onSuccess: (data: Report) => (report.value = data),
		onError: (error: unknown) =>
			(errorMessage.value = resourceErrorMessage(error)),
	}).fetch({ member: props.member, batch: props.batchName })
)

const print = () => window.print()
const formatDate = (date: string) => dayjs(date).format('DD MMM YYYY')

const breadcrumbs = computed(() => [
	{ label: __('Tests'), route: { name: 'Exams' } },
	{
		label: __('Progress report'),
		route: {
			name: 'ProgressReport',
			params: { batchName: props.batchName, member: props.member },
		},
	},
])

usePageMeta(() => ({ title: __('Progress report'), icon: brand.favicon }))
</script>

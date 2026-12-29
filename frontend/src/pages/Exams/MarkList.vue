<template>
	<PageHeader :breadcrumbs="breadcrumbs">
		<template #actions>
			<Button variant="solid" @click="print">{{ __('Print') }}</Button>
		</template>
	</PageHeader>

	<div v-if="errorMessage" class="p-5 text-base text-ink-red-3">
		{{ errorMessage }}
	</div>

	<div v-else-if="list" class="printable-report p-5">
		<h1 class="text-lg-semibold text-ink-gray-9">{{ list.title }}</h1>
		<p class="mb-4 text-base text-ink-gray-6">
			{{ list.batch_title }} · {{ formatDate(list.exam_date) }}
		</p>
		<div v-if="!list.rows.length" class="text-base text-ink-gray-6">
			{{ __('No approved results yet.') }}
		</div>
		<div v-else class="overflow-x-auto">
			<table class="w-full text-base">
				<thead>
					<tr class="border-b text-sm text-ink-gray-6">
						<th class="py-2 pe-3 text-start">{{ __('Rank') }}</th>
						<th class="py-2 pe-3 text-start">{{ __('Student') }}</th>
						<th
							v-for="section in list.sections"
							:key="section.subject"
							class="px-2 py-2"
						>
							{{ section.subject }} ({{ section.max_marks }})
						</th>
						<th class="px-2 py-2">{{ __('Total') }}</th>
						<th class="px-2 py-2">%</th>
					</tr>
				</thead>
				<tbody>
					<tr v-for="row in list.rows" :key="row.member" class="border-b">
						<td class="py-1 pe-3">{{ row.rank ?? '–' }}</td>
						<td class="py-1 pe-3">{{ row.member_name }}</td>
						<td
							v-for="section in row.sections"
							:key="section.subject"
							class="px-2 py-1 text-center"
						>
							{{ shortMark(section, row.absent) }}
						</td>
						<td class="px-2 py-1 text-center">
							{{ row.total === null ? '–' : `${row.total} / ${row.out_of}` }}
						</td>
						<td class="px-2 py-1 text-center">
							{{ row.percentage === null ? '–' : `${row.percentage}%` }}
						</td>
					</tr>
				</tbody>
			</table>
		</div>
	</div>
</template>

<script setup lang="ts">
import { Button, createResource, dayjs, usePageMeta } from 'frappe-ui'
import { computed, ref } from 'vue'
import PageHeader from '@/components/Layouts/pages/PageHeader.vue'
import { sessionStore } from '@/stores/session'
import { resourceErrorMessage } from '@/utils/resource'
import { handled, shortMark, type ExamResult } from '@/utils/exams'
import '@/styles/printReport.css'

type MarkListData = {
	title: string
	batch_title: string
	exam_date: string
	sections: { subject: string; max_marks: number }[]
	rows: ExamResult[]
}

const props = defineProps<{ examName: string }>()
const { brand } = sessionStore()

const list = ref<MarkListData | null>(null)
const errorMessage = ref('')

handled(
	createResource({
		url: 'lms.lms.exams.mark_list',
		onSuccess: (data: MarkListData) => (list.value = data),
		onError: (error: unknown) =>
			(errorMessage.value = resourceErrorMessage(error)),
	}).fetch({ exam: props.examName })
)

const print = () => window.print()
const formatDate = (date: string) => dayjs(date).format('DD MMM YYYY')

const breadcrumbs = computed(() => [
	{ label: __('Tests'), route: { name: 'Exams' } },
	{
		label: list.value?.title ?? props.examName,
		route: { name: 'ExamMarks', params: { examName: props.examName } },
	},
	{
		label: __('Mark list'),
		route: { name: 'MarkList', params: { examName: props.examName } },
	},
])

usePageMeta(() => ({ title: __('Mark list'), icon: brand.favicon }))
</script>

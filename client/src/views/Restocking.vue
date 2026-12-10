<template>
  <div class="restocking">
    <div class="page-header">
      <h2>{{ t('restocking.title') }}</h2>
      <p>{{ t('restocking.description') }}</p>
    </div>

    <div class="card budget-card">
      <div class="budget-row">
        <label class="budget-label" for="budget-slider">{{ t('restocking.budget') }}</label>
        <span class="budget-readout">{{ money(budget) }}</span>
      </div>
      <input
        id="budget-slider"
        v-model.number="budget"
        type="range"
        class="budget-slider"
        min="0"
        :max="MAX_BUDGET"
        step="250"
        :style="{ '--fill': fillPercent + '%' }"
      />
      <div class="slider-scale">
        <span>{{ money(0) }}</span>
        <span>{{ money(MAX_BUDGET) }}</span>
      </div>
    </div>

    <div class="stats-grid">
      <div class="stat-card info">
        <div class="stat-label">{{ t('restocking.budget') }}</div>
        <div class="stat-value">{{ money(budget) }}</div>
      </div>
      <div :class="['stat-card', overBudget ? 'danger' : 'success']">
        <div class="stat-label">{{ t('restocking.selectedTotal') }}</div>
        <div class="stat-value">{{ money2(selectedTotal) }}</div>
      </div>
      <div :class="['stat-card', remaining < 0 ? 'danger' : 'success']">
        <div class="stat-label">{{ t('restocking.remaining') }}</div>
        <div class="stat-value">{{ money2(remaining) }}</div>
      </div>
      <div class="stat-card warning">
        <div class="stat-label">{{ t('restocking.leadTime') }}</div>
        <div class="stat-value">{{ t('restocking.leadTimeDays', { days: leadTimeDays }) }}</div>
      </div>
    </div>

    <div v-if="successMessage" class="message message-success">{{ successMessage }}</div>
    <div v-if="submitError" class="message message-error">{{ submitError }}</div>

    <div v-if="loading" class="loading">{{ t('common.loading') }}</div>
    <div v-else-if="error" class="error">{{ error }}</div>
    <div v-else class="card">
      <div class="card-header">
        <h3 class="card-title">{{ t('restocking.recommendations') }}</h3>
        <div class="actions">
          <span v-if="overBudget" class="over-budget">{{ t('restocking.overBudget') }}</span>
          <button class="place-order" :disabled="!canPlaceOrder" @click="placeOrder">
            {{ placing ? t('restocking.placing') : t('restocking.placeOrder') }}
          </button>
        </div>
      </div>

      <div v-if="rows.length === 0" class="empty">{{ t('restocking.noRecommendations') }}</div>
      <div v-else class="table-container">
        <table>
          <thead>
            <tr>
              <th>{{ t('restocking.table.include') }}</th>
              <th>{{ t('restocking.table.sku') }}</th>
              <th>{{ t('restocking.table.name') }}</th>
              <th>{{ t('restocking.table.quantity') }}</th>
              <th>{{ t('restocking.table.unitCost') }}</th>
              <th>{{ t('restocking.table.lineTotal') }}</th>
              <th>{{ t('restocking.table.leadTime') }}</th>
            </tr>
          </thead>
          <tbody>
            <tr v-for="row in rows" :key="row.sku" :class="{ excluded: !row.included }">
              <td><input v-model="row.included" type="checkbox" :aria-label="t('restocking.table.include')" /></td>
              <td><strong>{{ row.sku }}</strong></td>
              <td>{{ row.name }}</td>
              <td>
                <input
                  v-model.number="row.quantity"
                  type="number"
                  min="1"
                  step="1"
                  class="qty-input"
                />
              </td>
              <td>{{ money2(row.unit_cost) }}</td>
              <td><strong>{{ money2(lineTotal(row)) }}</strong></td>
              <td>{{ t('restocking.leadTimeDays', { days: row.lead_time_days }) }}</td>
            </tr>
          </tbody>
        </table>
      </div>
    </div>
  </div>
</template>

<script>
import { ref, computed, watch, onMounted, onBeforeUnmount } from 'vue'
import { api } from '../api'
import { useI18n } from '../composables/useI18n'
import { formatCurrency, formatCurrencyWithDecimals } from '../utils/currency'

const MAX_BUDGET = 25000
const DEBOUNCE_MS = 300

export default {
  name: 'Restocking',
  setup() {
    const { t, currentCurrency } = useI18n()

    const budget = ref(10000)
    const rows = ref([])
    const loading = ref(true)
    const error = ref(null)
    const placing = ref(false)
    const submitError = ref(null)
    const successMessage = ref(null)

    let debounceTimer = null
    // Guards against out-of-order responses when the slider moves quickly
    let requestSeq = 0

    // Budget and API values are USD; convert only for display
    // Cents shown for USD so unit cost, line totals and remaining visibly add up (JPY stays whole yen)
    const money2 = (amount) => formatCurrencyWithDecimals(amount, currentCurrency.value, 2)
    const money = (amount) => formatCurrency(amount, currentCurrency.value)

    const fillPercent = computed(() => (Math.min(budget.value, MAX_BUDGET) / MAX_BUDGET) * 100)

    // Quantity may be blank/invalid mid-edit; treat as 0 so totals stay numeric
    const safeQty = (row) => (Number.isFinite(row.quantity) && row.quantity > 0 ? Math.floor(row.quantity) : 0)
    const lineTotal = (row) => safeQty(row) * row.unit_cost

    const selectedRows = computed(() => rows.value.filter(r => r.included && safeQty(r) > 0))
    const selectedTotal = computed(() => selectedRows.value.reduce((sum, r) => sum + lineTotal(r), 0))
    const remaining = computed(() => budget.value - selectedTotal.value)
    const overBudget = computed(() => selectedTotal.value > budget.value)
    const leadTimeDays = computed(() =>
      selectedRows.value.reduce((max, r) => Math.max(max, r.lead_time_days), 0)
    )

    const canPlaceOrder = computed(() =>
      selectedRows.value.length > 0 && !overBudget.value && !placing.value
    )

    const loadRecommendations = async () => {
      const seq = ++requestSeq
      try {
        error.value = null
        const data = await api.getRestockRecommendations(budget.value)
        if (seq !== requestSeq) return
        // Fresh fetch discards local edits and re-checks every line
        rows.value = data.lines.map(line => ({ ...line, included: true }))
      } catch (err) {
        if (seq !== requestSeq) return
        error.value = 'Failed to load recommendations: ' + err.message
      } finally {
        if (seq === requestSeq) loading.value = false
      }
    }

    watch(budget, () => {
      successMessage.value = null
      submitError.value = null
      clearTimeout(debounceTimer)
      debounceTimer = setTimeout(loadRecommendations, DEBOUNCE_MS)
    })

    const placeOrder = async () => {
      if (!canPlaceOrder.value) return
      placing.value = true
      submitError.value = null
      successMessage.value = null
      try {
        const order = await api.createRestockOrder({
          budget: budget.value,
          lines: selectedRows.value.map(r => ({ sku: r.sku, quantity: safeQty(r) }))
        })
        successMessage.value = t('restocking.orderPlaced', {
          id: order.id,
          days: order.lead_time_days
        })
        await loadRecommendations()
      } catch (err) {
        submitError.value = err.response?.data?.detail || err.message
      } finally {
        placing.value = false
      }
    }

    onMounted(loadRecommendations)
    onBeforeUnmount(() => clearTimeout(debounceTimer))

    return {
      t,
      MAX_BUDGET,
      budget,
      rows,
      loading,
      error,
      placing,
      submitError,
      successMessage,
      money,
      fillPercent,
      money2,
      lineTotal,
      selectedTotal,
      remaining,
      overBudget,
      leadTimeDays,
      canPlaceOrder,
      placeOrder
    }
  }
}
</script>

<style scoped>
.budget-card {
  padding: 1.25rem 1.5rem;
  margin-bottom: 1.5rem;
}

.budget-row {
  display: flex;
  justify-content: space-between;
  align-items: baseline;
  margin-bottom: 0.75rem;
}

.budget-label {
  font-size: 0.875rem;
  font-weight: 600;
  color: #64748b;
}

.budget-readout {
  font-size: 1.5rem;
  font-weight: 700;
  color: #0f172a;
}

.slider-scale {
  display: flex;
  justify-content: space-between;
  margin-top: 0.5rem;
  font-size: 0.75rem;
  color: #64748b;
}

/* Slider: filled blue portion is driven by the --fill custom property */
.budget-slider {
  -webkit-appearance: none;
  appearance: none;
  width: 100%;
  height: 8px;
  border-radius: 4px;
  outline: none;
  background: linear-gradient(to right, #3b82f6 0, #3b82f6 var(--fill, 0%), #e2e8f0 var(--fill, 0%), #e2e8f0 100%);
}

.budget-slider::-webkit-slider-thumb {
  -webkit-appearance: none;
  appearance: none;
  width: 20px;
  height: 20px;
  border-radius: 50%;
  background: #ffffff;
  border: 2px solid #3b82f6;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.2);
  cursor: pointer;
}

.budget-slider::-moz-range-thumb {
  width: 16px;
  height: 16px;
  border-radius: 50%;
  background: #ffffff;
  border: 2px solid #3b82f6;
  box-shadow: 0 1px 3px rgba(15, 23, 42, 0.2);
  cursor: pointer;
}

.budget-slider:focus-visible::-webkit-slider-thumb {
  box-shadow: 0 0 0 4px rgba(59, 130, 246, 0.3);
}

.actions {
  display: flex;
  align-items: center;
  gap: 1rem;
}

.over-budget {
  font-size: 0.875rem;
  color: #ef4444;
  font-weight: 500;
}

.place-order {
  padding: 0.5rem 1.25rem;
  background: #3b82f6;
  color: #ffffff;
  border: none;
  border-radius: 6px;
  font-size: 0.875rem;
  font-weight: 600;
  cursor: pointer;
  transition: background 0.2s;
}

.place-order:hover:not(:disabled) {
  background: #2563eb;
}

.place-order:disabled {
  background: #cbd5e1;
  cursor: not-allowed;
}

.qty-input {
  width: 80px;
  padding: 0.25rem 0.5rem;
  border: 1px solid #e2e8f0;
  border-radius: 6px;
  color: #0f172a;
}

tr.excluded td {
  color: #94a3b8;
}

.message {
  padding: 0.75rem 1rem;
  border-radius: 6px;
  margin-bottom: 1rem;
  font-size: 0.875rem;
}

.message-success {
  background: #f0fdf4;
  color: #166534;
  border: 1px solid #bbf7d0;
}

.message-error {
  background: #fef2f2;
  color: #991b1b;
  border: 1px solid #fecaca;
}

.empty {
  padding: 2rem;
  text-align: center;
  color: #64748b;
}
</style>

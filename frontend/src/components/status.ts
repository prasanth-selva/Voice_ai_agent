export function statusTone(status: string) {
  if (['confirmed', 'completed', 'accepted', 'ready', 'resolved', 'active'].includes(status)) return 'green'
  if (['pending_confirmation', 'awaiting_review', 'collecting', 'offered', 'claimed', 'rescheduling_required'].includes(status)) return 'amber'
  if (['cancelled', 'human_assistance_required', 'escalated', 'unable_to_complete', 'failed', 'expired', 'no_answer'].includes(status)) return 'red'
  if (['rescheduled', 'in_progress', 'on_the_way', 'arrived', 'acknowledged', 'assigned'].includes(status)) return 'sky'
  return 'slate'
}


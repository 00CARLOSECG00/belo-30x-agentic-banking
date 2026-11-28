/** API paths used by the alerts and the signed links (UC10). */
export const alertEndpoints = {
  magicLink: '/api/proposals/{proposal_id}/magic-link',
  notify: '/api/proposals/{proposal_id}/notify',
} as const

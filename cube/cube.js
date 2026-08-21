module.exports = {
  schemaPath: 'model',
  cacheAndQueueDriver: 'memory',
  queryRewrite: (query, { securityContext }) => {
    if (securityContext && securityContext.role === 'regional_manager') {
      if (!securityContext.region) {
        throw new Error('regional_manager requires region in security context');
      }
      query.filters = query.filters || [];
      const members = [...(query.measures || []), ...(query.dimensions || [])];
      if (members.some((member) => member.startsWith('sales.'))) {
        query.filters.push({
          member: 'sales.region',
          operator: 'equals',
          values: [securityContext.region],
        });
      }
      if (members.some((member) => member.startsWith('inventory.'))) {
        query.filters.push({
          member: 'inventory.region',
          operator: 'equals',
          values: [securityContext.region],
        });
      }
    }
    return query;
  },
};

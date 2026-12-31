/**
 * Edition settings. The Online edition ships the same screens with its own copy
 * of this file, where fields carry the x_ prefix and the refresh goes through a
 * server action.
 */
export const edition = {
    name: "full",
    prefix: "prisma_",
    // the server refreshes the figures when the Replenishment screen opens
    refreshOnOpenClient: false,
    /**
     * Recalculate the forecast columns of the given reordering rules.
     * @param {object} orm
     * @param {number[]|false} ids  false refreshes every rule
     */
    async refreshOrderpoints(orm, ids) {
        return orm.call("stock.warehouse.orderpoint", "prisma_refresh_forecast", [], {
            ids: ids || false,
        });
    },
};

export function pf(name) {
    return edition.prefix + name;
}

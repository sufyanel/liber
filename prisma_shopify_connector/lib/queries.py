"""GraphQL documents sent to the Shopify Admin API (written for version 2026-10).

Every document has an operation name. The test fake answers by that name, so keep them unique.
"""

MONEY = 'shopMoney { amount currencyCode } presentmentMoney { amount currencyCode }'

ADDRESS_FIELDS = """
    firstName lastName name company phone
    address1 address2 city zip province provinceCode country countryCodeV2
"""

SHOP = """
query ShopInfo {
  shop { name email currencyCode ianaTimezone myshopifyDomain }
}
"""

LOCATIONS = """
query Locations($after: String) {
  locations(first: 50, after: $after, includeInactive: true) {
    pageInfo { hasNextPage endCursor }
    nodes { id name isActive fulfillsOnlineOrders address { city countryCode } }
  }
}
"""

_VARIANT_FIELDS = """
    id title sku barcode price compareAtPrice position taxable
    selectedOptions { name value }
    inventoryItem {
      id tracked requiresShipping
      unitCost { amount }
      measurement { weight { value unit } }
    }
    metafields(first: 30, keys: $metafieldKeys) { nodes { namespace key value type } }
"""

_PRODUCT_FIELDS = """
    id title handle status vendor productType tags descriptionHtml updatedAt
    options { name position optionValues { name } }
    featuredMedia { ... on MediaImage { image { url } } }
    metafields(first: 30, keys: $metafieldKeys) { nodes { namespace key value type } }
    variants(first: 100) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
""" % _VARIANT_FIELDS

PRODUCTS = """
query Products($after: String, $query: String, $metafieldKeys: [String!]) {
  products(first: 25, after: $after, query: $query, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes { %s }
  }
}
""" % _PRODUCT_FIELDS

PRODUCT = """
query Product($id: ID!, $metafieldKeys: [String!]) {
  product(id: $id) { %s }
}
""" % _PRODUCT_FIELDS

PRODUCT_VARIANTS_PAGE = """
query ProductVariantsPage($id: ID!, $after: String, $metafieldKeys: [String!]) {
  product(id: $id) {
    variants(first: 100, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes { %s }
    }
  }
}
""" % _VARIANT_FIELDS

PRODUCT_SET = """
mutation ProductSet($input: ProductSetInput!) {
  productSet(synchronous: true, input: $input) {
    product {
      id status
      variants(first: 250) {
        nodes { id sku barcode selectedOptions { name value } inventoryItem { id } }
      }
    }
    userErrors { field message code }
  }
}
"""

VARIANTS_BULK_UPDATE = """
mutation VariantsBulkUpdate($productId: ID!, $variants: [ProductVariantsBulkInput!]!) {
  productVariantsBulkUpdate(productId: $productId, variants: $variants) {
    productVariants { id price sku barcode }
    userErrors { field message code }
  }
}
"""

INVENTORY_LEVELS = """
query InventoryLevels($ids: [ID!]!, $locationId: ID!) {
  nodes(ids: $ids) {
    ... on InventoryItem {
      id
      inventoryLevel(locationId: $locationId) {
        quantities(names: ["available", "on_hand"]) { name quantity }
      }
    }
  }
}
"""

INVENTORY_SET = """
mutation InventorySet($input: InventorySetQuantitiesInput!, $key: String!) {
  inventorySetQuantities(input: $input) @idempotent(key: $key) {
    inventoryAdjustmentGroup { id }
    userErrors { field message code }
  }
}
"""

_ORDER_FIELDS = """
    id legacyResourceId name email phone createdAt updatedAt processedAt cancelledAt cancelReason
    closed test displayFinancialStatus displayFulfillmentStatus taxesIncluded currencyCode
    note tags paymentGatewayNames sourceName presentmentCurrencyCode
    customAttributes { key value }
    risk { recommendation assessments { riskLevel } }
    customer {
      id firstName lastName note tags
      defaultEmailAddress { emailAddress }
      defaultPhoneNumber { phoneNumber }
      defaultAddress { %(addr)s }
    }
    billingAddress { %(addr)s }
    shippingAddress { %(addr)s }
    totalPriceSet { %(money)s }
    subtotalPriceSet { %(money)s }
    totalTaxSet { %(money)s }
    totalDiscountsSet { %(money)s }
    totalShippingPriceSet { %(money)s }
    totalTipReceivedSet { %(money)s }
    totalRefundedSet { %(money)s }
    lineItems(first: 250) {
      nodes {
        id name title sku quantity currentQuantity requiresShipping isGiftCard
        variant { id }
        product { id }
        originalUnitPriceSet { %(money)s }
        discountAllocations { allocatedAmountSet { %(money)s } }
        taxLines { title rate priceSet { %(money)s } }
        customAttributes { key value }
      }
    }
    shippingLines(first: 20) {
      nodes {
        title code
        originalPriceSet { %(money)s }
        discountedPriceSet { %(money)s }
        taxLines { title rate priceSet { %(money)s } }
      }
    }
    refunds(first: 50) {
      id createdAt note
      totalRefundedSet { %(money)s }
      refundLineItems(first: 100) {
        nodes {
          quantity restockType
          lineItem { id }
          subtotalSet { %(money)s }
          totalTaxSet { %(money)s }
        }
      }
    }
""" % {'addr': ADDRESS_FIELDS, 'money': MONEY}

ORDERS = """
query Orders($after: String, $query: String) {
  orders(first: 20, after: $after, query: $query, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes { %s }
  }
}
""" % _ORDER_FIELDS

ORDER = """
query Order($id: ID!) {
  order(id: $id) { %s }
}
""" % _ORDER_FIELDS

FULFILLMENT_ORDERS = """
query FulfillmentOrders($id: ID!) {
  order(id: $id) {
    id
    fulfillmentOrders(first: 20) {
      nodes {
        id status
        assignedLocation { location { id } }
        lineItems(first: 250) {
          nodes { id remainingQuantity lineItem { id } }
        }
      }
    }
  }
}
"""

FULFILLMENT_CREATE = """
mutation FulfillmentCreate($fulfillment: FulfillmentInput!) {
  fulfillmentCreate(fulfillment: $fulfillment) {
    fulfillment { id status }
    userErrors { field message }
  }
}
"""

WEBHOOKS = """
query Webhooks($after: String) {
  webhookSubscriptions(first: 100, after: $after) {
    pageInfo { hasNextPage endCursor }
    nodes { id topic uri }
  }
}
"""

WEBHOOK_CREATE = """
mutation WebhookCreate($topic: WebhookSubscriptionTopic!, $sub: WebhookSubscriptionInput!) {
  webhookSubscriptionCreate(topic: $topic, webhookSubscription: $sub) {
    webhookSubscription { id topic uri }
    userErrors { field message }
  }
}
"""

WEBHOOK_DELETE = """
mutation WebhookDelete($id: ID!) {
  webhookSubscriptionDelete(id: $id) {
    deletedWebhookSubscriptionId
    userErrors { field message }
  }
}
"""

WEBHOOK_TOPICS = {
    'ORDERS_CREATE': 'order',
    'ORDERS_UPDATED': 'order',
    'ORDERS_PAID': 'order',
    'ORDERS_CANCELLED': 'order',
    'PRODUCTS_CREATE': 'product',
    'PRODUCTS_UPDATE': 'product',
    'PRODUCTS_DELETE': 'product',
    'CUSTOMERS_CREATE': 'customer',
    'CUSTOMERS_UPDATE': 'customer',
}
# handled by the webhook controller itself, not by the queue
APP_TOPICS = ('APP_UNINSTALLED',)

APP_UNINSTALL = """
mutation AppUninstall {
  appUninstall {
    app { id }
    userErrors { field message }
  }
}
"""

ORDER_CANCEL = """
mutation OrderCancel($orderId: ID!, $reason: OrderCancelReason!, $restock: Boolean!, $notifyCustomer: Boolean,
                     $refundMethod: OrderCancelRefundMethodInput, $staffNote: String) {
  orderCancel(orderId: $orderId, reason: $reason, restock: $restock, notifyCustomer: $notifyCustomer,
              refundMethod: $refundMethod, staffNote: $staffNote) {
    job { id done }
    orderCancelUserErrors { field message code }
  }
}
"""

ACCESS_SCOPES = """
query AccessScopes {
  currentAppInstallation { accessScopes { handle } }
}
"""

# scopes the connector needs, and what breaks without them
REQUIRED_SCOPES = {
    'read_products': 'reading products',
    'write_products': 'sending products and prices',
    'read_inventory': 'reading stock',
    'write_inventory': 'sending stock',
    'read_locations': 'listing locations',
    'read_orders': 'reading orders',
    'read_customers': 'reading customers',
    'read_merchant_managed_fulfillment_orders': 'sending shipments',
    'write_merchant_managed_fulfillment_orders': 'sending shipments',
}
OPTIONAL_SCOPES = {
    'read_all_orders': 'orders older than 60 days',
    'write_customers': 'sending customers to Shopify',
    'read_shopify_payments_payouts': 'Shopify Payments payouts',
    'read_assigned_fulfillment_orders': 'shipments of orders assigned to a location',
    'write_assigned_fulfillment_orders': 'shipments of orders assigned to a location',
    'write_orders': 'cancelling orders in Shopify from Odoo',
}

_CUSTOMER_FIELDS = """
    id firstName lastName note tags updatedAt
    defaultEmailAddress { emailAddress }
    defaultPhoneNumber { phoneNumber }
    defaultAddress { %s }
    numberOfOrders
    amountSpent { amount currencyCode }
""" % ADDRESS_FIELDS

CUSTOMERS = """
query Customers($after: String, $query: String) {
  customers(first: 50, after: $after, query: $query, sortKey: UPDATED_AT) {
    pageInfo { hasNextPage endCursor }
    nodes { %s }
  }
}
""" % _CUSTOMER_FIELDS

CUSTOMER = """
query Customer($id: ID!) {
  customer(id: $id) { %s }
}
""" % _CUSTOMER_FIELDS

CUSTOMER_CREATE = """
mutation CustomerCreate($input: CustomerInput!) {
  customerCreate(input: $input) {
    customer { id }
    userErrors { field message }
  }
}
"""

CUSTOMER_UPDATE = """
mutation CustomerUpdate($input: CustomerInput!) {
  customerUpdate(input: $input) {
    customer { id }
    userErrors { field message }
  }
}
"""

PAYOUTS = """
query Payouts($after: String, $query: String) {
  shopifyPaymentsAccount {
    payouts(first: 50, after: $after, query: $query) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id issuedAt status
        net { amount currencyCode }
        summary {
          chargesFee { amount } chargesGross { amount }
          refundsFee { amount } refundsFeeGross { amount }
          adjustmentsFee { amount } adjustmentsGross { amount }
        }
      }
    }
  }
}
"""

BALANCE_TRANSACTIONS = """
query BalanceTransactions($after: String, $query: String) {
  shopifyPaymentsAccount {
    balanceTransactions(first: 100, after: $after, query: $query) {
      pageInfo { hasNextPage endCursor }
      nodes {
        id type
        amount { amount } fee { amount } net { amount }
        associatedOrder { id name }
      }
    }
  }
}
"""


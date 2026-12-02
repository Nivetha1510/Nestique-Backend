from .models import Cart, CartItem

MAX_QTY = 20


def get_cart(request, create=True):
    if request.user.is_authenticated:
        if create:
            return Cart.objects.get_or_create(user=request.user)[0]
        return Cart.objects.filter(user=request.user).first()
    if not request.session.session_key:
        if not create:
            return None
        request.session.save()
    key = request.session.session_key
    cart = Cart.objects.filter(user=None, session_key=key).first()
    if not cart and create:
        cart = Cart.objects.create(session_key=key)
    return cart


def add_item(cart, product, color, qty):
    item, created = CartItem.objects.get_or_create(cart=cart, product=product, color=color, defaults={"qty": 0})
    item.qty = min(item.qty + qty, MAX_QTY, max(product.stock, 1))
    item.save()
    cart.save()  # bump updated time
    return item


def merge_cart(guest_key, user):
    """Move a guest's cart into the user's cart after login."""
    if not guest_key:
        return
    guest = Cart.objects.filter(user=None, session_key=guest_key).first()
    if not guest:
        return
    cart = Cart.objects.get_or_create(user=user)[0]
    for item in guest.items.select_related("product"):
        add_item(cart, item.product, item.color, item.qty)
    if guest.coupon_code and not cart.coupon_code:
        cart.coupon_code = guest.coupon_code
        cart.save()
    guest.delete()


def cart_lines(cart):
    if not cart:
        return []
    return [{"product": i.product, "color": i.color, "qty": i.qty, "item_id": i.id}
            for i in cart.items.select_related("product").filter(product__active=True)]

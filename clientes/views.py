import re

from django.contrib import messages
from django.db import transaction
from django.db.models import DecimalField, F, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.core.paginator import Paginator
from django.shortcuts import get_object_or_404, redirect, render

from .forms import ClienteForm
from .models import Cliente


def _com_saldo(queryset):
    campo_decimal = DecimalField(max_digits=12, decimal_places=2)
    return (
        queryset
        .annotate(
            total_fiado_aberto=Coalesce(
                Sum(
                    'vendas__total',
                    filter=Q(vendas__fiado__pago=False),
                ),
                Value(0),
                output_field=campo_decimal,
            ),
            total_fiado_pago_parcial=Coalesce(
                Sum(
                    'vendas__fiado__valor_pago',
                    filter=Q(vendas__fiado__pago=False),
                ),
                Value(0),
                output_field=campo_decimal,
            ),
        )
        .annotate(
            saldo_devedor=F('total_fiado_aberto') - F('total_fiado_pago_parcial')
        )
    )


def home(request):
    clientes = _com_saldo(Cliente.objects.filter(ativo=True)).order_by('nome', 'id')
    pagina = Paginator(clientes, 20).get_page(request.GET.get('page'))
    return render(request, 'clientes/home.html', {'clientes': pagina})


def adicionar(request):
    form = ClienteForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Cliente cadastrado com sucesso.')
        return redirect('clientes:home')
    return render(request, 'clientes/form.html', {'form': form, 'titulo': 'Adicionar cliente'})


@transaction.atomic
def editar(request, id):
    cliente = get_object_or_404(Cliente.objects.select_for_update(), id=id, ativo=True)
    form = ClienteForm(request.POST or None, instance=cliente)
    if request.method == 'POST' and form.is_valid():
        form.save()
        messages.success(request, 'Cliente atualizado com sucesso.')
        return redirect('clientes:home')
    return render(
        request,
        'clientes/form.html',
        {'form': form, 'cliente': cliente, 'titulo': 'Editar cliente'},
    )


@transaction.atomic
def remover(request, id):
    clientes = Cliente.objects.filter(ativo=True)
    if request.method == 'POST':
        # A finalização da venda também bloqueia o cliente antes de gravar.
        clientes = clientes.select_for_update(no_key=True)
    cliente = get_object_or_404(clientes, id=id)
    abertas = cliente.vendas.filter(fiado__pago=False)
    if request.method == 'POST':
        # A edição de itens pode alterar o total enquanto a confirmação está aberta.
        abertas = abertas.select_for_update()
    pendente = any(
        total > pago for total, pago in abertas.values_list('total', 'fiado__valor_pago')
    )

    if request.method == 'POST':
        if pendente:
            messages.error(request, 'Não é possível remover o cliente com fiado em aberto.')
        elif cliente.vendas.exists() or cliente.recebimentos_fiado.exists():
            cliente.ativo = False
            cliente.save(update_fields=['ativo'])
            messages.success(request, 'Cliente removido. Histórico financeiro preservado.')
        else:
            cliente.delete()
            messages.success(request, 'Cliente removido com sucesso.')
        return redirect('clientes:home')
    return render(request, 'clientes/remover.html', {'cliente': cliente, 'pendente': pendente})


def buscar(request):
    query = request.GET.get('q', '').strip()
    clientes = Cliente.objects.none()

    if query:
        filtro = Q(nome__icontains=query) | Q(email__icontains=query)
        celular_query = re.sub(r'\D', '', query)
        if celular_query:
            filtro |= Q(celular__icontains=celular_query)

        clientes = _com_saldo(Cliente.objects.filter(filtro, ativo=True))

    return render(
        request,
        'clientes/buscar.html',
        {'clientes': clientes, 'query': query},
    )

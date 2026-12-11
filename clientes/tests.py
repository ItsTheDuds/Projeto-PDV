from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from fiado.models import AplicacaoRecebimento, Fiado, RecebimentoFiado
from vendas.models import Venda

from .forms import ClienteForm
from .models import Cliente


class ClienteFormTests(TestCase):
    def test_celular_e_obrigatorio(self):
        form = ClienteForm(data={'nome': 'Maria', 'celular': '', 'email': ''})
        self.assertFalse(form.is_valid())
        self.assertIn('celular', form.errors)

    def test_email_e_opcional(self):
        form = ClienteForm(
            data={'nome': 'Maria', 'celular': '61999999999', 'email': ''}
        )
        self.assertTrue(form.is_valid())

    def test_celular_formatado_e_normalizado(self):
        form = ClienteForm(
            data={'nome': 'Maria', 'celular': '(61) 99999-9999', 'email': ''}
        )
        self.assertTrue(form.is_valid())
        self.assertEqual(form.cleaned_data['celular'], '61999999999')

    def test_celular_sem_ddd_e_invalido(self):
        form = ClienteForm(
            data={'nome': 'Maria', 'celular': '99999-9999', 'email': ''}
        )
        self.assertFalse(form.is_valid())
        self.assertIn('celular', form.errors)

    def test_telefone_fixo_e_invalido_como_celular(self):
        form = ClienteForm(
            data={'nome': 'Maria', 'celular': '(61) 3333-4444', 'email': ''}
        )
        self.assertFalse(form.is_valid())
        self.assertIn('celular', form.errors)

    def test_celular_com_letras_e_invalido(self):
        form = ClienteForm(
            data={'nome': 'Maria', 'celular': '(61) 9999A-9999', 'email': ''}
        )
        self.assertFalse(form.is_valid())
        self.assertIn('celular', form.errors)


class RemoverClienteTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user(username='operador'))
        self.cliente = Cliente.objects.create(nome='Cliente Teste', celular='61999999999')
        self.url = reverse('clientes:remover', args=[self.cliente.pk])

    def criar_fiado(self):
        venda = Venda.objects.create(
            cliente=self.cliente, forma_pagamento=Venda.FIADO, total=Decimal('10.00'),
        )
        return Fiado.objects.create(venda=venda)

    def test_quitado_sai_do_cadastro_e_do_caixa_mas_mantem_historico(self):
        fiado = self.criar_fiado()
        for valor in (Decimal('3.50'), Decimal('6.50')):
            recibo = RecebimentoFiado.objects.create(cliente=self.cliente, valor_total=valor)
            AplicacaoRecebimento.objects.create(recebimento=recibo, fiado=fiado, valor=valor)
            fiado.registrar_pagamento(valor)
        self.assertRedirects(self.client.post(self.url), reverse('clientes:home'))
        for pagina in ('clientes:home', 'clientes:buscar', 'vendas:home', 'fiado:home'):
            resposta = self.client.get(reverse(pagina), {'q': 'Teste'})
            self.assertNotContains(resposta, self.cliente.nome)
        fiado.refresh_from_db()
        self.assertTrue(fiado.pago)
        self.assertEqual(fiado.venda.cliente, self.cliente)
        self.assertEqual(self.cliente.recebimentos_fiado.count(), 2)
        self.assertEqual(fiado.aplicacoes_recebimento.count(), 2)
        historico = reverse('fiado:cliente_historico', args=[self.cliente.pk])
        self.assertContains(self.client.get(historico), self.cliente.nome)
        comprovante = reverse('fiado:imprimir_recebimento', args=[self.cliente.pk, recibo.pk])
        self.assertContains(self.client.get(comprovante), self.cliente.nome)

    def test_revalida_divida_ao_confirmar(self):
        self.criar_fiado().marcar_como_pago()
        self.assertEqual(self.client.get(self.url).status_code, 200)
        self.criar_fiado().registrar_pagamento(Decimal('9.99'))
        resposta = self.client.post(self.url, follow=True)
        self.assertContains(resposta, 'fiado em aberto')
        self.assertContains(resposta, self.cliente.nome)
        self.assertNotContains(self.client.get(self.url), 'type="submit" class="btn btn-danger"')

    def test_sem_historico_exclui_cadastro(self):
        self.client.post(self.url)
        self.assertFalse(Cliente.objects.filter(pk=self.cliente.pk).exists())

    def test_impede_nova_venda_com_cadastro_arquivado(self):
        self.criar_fiado().marcar_como_pago()
        self.client.post(self.url)
        resposta = self.client.post(reverse('vendas:finalizar'), {
            'cliente_id': self.cliente.pk, 'forma_pagamento': Venda.FIADO,
            'itens': [{'produto_id': 1, 'quantidade': 1}],
        }, content_type='application/json')
        self.assertEqual(resposta.status_code, 400)
        self.assertIn('Cliente', resposta.json()['erro'])
        self.assertEqual(Venda.objects.count(), 1)

    def test_saldo_zero_sem_marcacao_de_quitacao_nao_reabre_divida(self):
        fiado = self.criar_fiado()
        Fiado.objects.filter(pk=fiado.pk).update(valor_pago=fiado.venda.total)
        self.client.post(self.url)
        self.cliente.refresh_from_db()
        self.assertFalse(self.cliente.ativo)
        self.assertNotContains(self.client.get(reverse('fiado:home')), self.cliente.nome)
        resposta = self.client.post(reverse('fiado:editar_itens', args=[fiado.pk]), follow=True)
        self.assertContains(resposta, 'cliente arquivado')

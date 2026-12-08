
from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("produtos", "0007_produto_alt_port_produto_larg_port"),
    ]

    operations = [
        # Cria índices independentes para as FKs antigas.
        # Isso permite remover os índices UNIQUE compostos.

        migrations.RunSQL(
            sql="""
                CREATE INDEX idx_codigoproduto_vinc_emp
                ON produtos_codigoproduto (vinc_emp_id);

                CREATE INDEX idx_produto_vinc_emp
                ON produtos_produto (vinc_emp_id);

                CREATE INDEX idx_produtofornecedor_vinc_emp
                ON produtos_produtofornecedor (vinc_emp_id);
            """,
            reverse_sql="""
                DROP INDEX idx_codigoproduto_vinc_emp
                ON produtos_codigoproduto;

                DROP INDEX idx_produto_vinc_emp
                ON produtos_produto;

                DROP INDEX idx_produtofornecedor_vinc_emp
                ON produtos_produtofornecedor;
            """,
        ),

        # Remove as constraints antigas
        migrations.RemoveConstraint(
            model_name="codigoproduto",
            name="unique_codigo_por_empresa",
        ),
        migrations.RemoveConstraint(
            model_name="produto",
            name="unique_codigo_produto_empresa",
        ),
        migrations.RemoveConstraint(
            model_name="produtofornecedor",
            name="unique_codigo_fornecedor_por_empresa",
        ),

        # Renomeia os campos
        migrations.RenameField(
            model_name="codigoproduto",
            old_name="vinc_emp",
            new_name="empresa",
        ),
        migrations.RenameField(
            model_name="produto",
            old_name="vinc_emp",
            new_name="empresa",
        ),
        migrations.RenameField(
            model_name="produtofornecedor",
            old_name="vinc_emp",
            new_name="empresa",
        ),

        # Cria as novas constraints
        migrations.AddConstraint(
            model_name="codigoproduto",
            constraint=models.UniqueConstraint(
                fields=("empresa", "codigo"),
                name="unique_codigo_por_empresa",
            ),
        ),
        migrations.AddConstraint(
            model_name="produto",
            constraint=models.UniqueConstraint(
                fields=("codigo", "empresa"),
                name="unique_codigo_produto_empresa",
            ),
        ),
        migrations.AddConstraint(
            model_name="produtofornecedor",
            constraint=models.UniqueConstraint(
                fields=("empresa", "fornecedor", "codigo_fornecedor"),
                name="unique_codigo_fornecedor_por_empresa",
            ),
        ),
    ]

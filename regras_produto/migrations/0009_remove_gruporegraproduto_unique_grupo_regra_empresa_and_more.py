
from django.db import migrations, models


def criar_indices_auxiliares(apps, schema_editor):
    indices = [
        ("GrupoRegraProduto", "idx_grupreg_vinc_emp"),
        ("RegraProduto", "idx_regraprod_vinc_emp"),
    ]

    with schema_editor.connection.cursor() as cursor:
        for model_name, indice in indices:
            model = apps.get_model("regras_produto", model_name)
            tabela = model._meta.db_table

            cursor.execute(
                f"SHOW INDEX FROM `{tabela}` WHERE Key_name = %s",
                [indice],
            )

            if not cursor.fetchone():
                cursor.execute(
                    f"CREATE INDEX `{indice}` "
                    f"ON `{tabela}` (`vinc_emp_id`)"
                )


def remover_se_existir(model_label, nome):
    def forwards(apps, schema_editor):
        model = apps.get_model("regras_produto", model_label)
        tabela = model._meta.db_table

        with schema_editor.connection.cursor() as cursor:
            cursor.execute(
                f"SHOW INDEX FROM `{tabela}` WHERE Key_name = %s",
                [nome],
            )

            if cursor.fetchone():
                cursor.execute(
                    f"ALTER TABLE `{tabela}` DROP INDEX `{nome}`"
                )

    return forwards


def tolerante_remove_constraint(model_name, label, nome):
    return migrations.SeparateDatabaseAndState(
        state_operations=[
            migrations.RemoveConstraint(
                model_name=model_name,
                name=nome,
            ),
        ],
        database_operations=[
            migrations.RunPython(
                remover_se_existir(label, nome),
                migrations.RunPython.noop,
            ),
        ],
    )


class Migration(migrations.Migration):

    dependencies = [
        ("regras_produto", "0008_condicaoregraproduto_regra_and_more"),
    ]

    operations = [
        # 1. Cria índices independentes para as FKs
        migrations.RunPython(
            criar_indices_auxiliares,
            migrations.RunPython.noop,
        ),

        # 2. Remove constraints antigas
        tolerante_remove_constraint(
            "gruporegraproduto",
            "GrupoRegraProduto",
            "unique_grupo_regra_empresa",
        ),

        tolerante_remove_constraint(
            "regraproduto",
            "RegraProduto",
            "unique_codigo_regra_por_empresa",
        ),

        tolerante_remove_constraint(
            "regraproduto",
            "RegraProduto",
            "unique_cod_local_regra_empresa",
        ),

        # 3. Remove índice antigo
        migrations.SeparateDatabaseAndState(
            state_operations=[
                migrations.RemoveIndex(
                    model_name="regraproduto",
                    name="regras_prod_vinc_em_701791_idx",
                ),
            ],
            database_operations=[
                migrations.RunPython(
                    remover_se_existir(
                        "RegraProduto",
                        "regras_prod_vinc_em_701791_idx",
                    ),
                    migrations.RunPython.noop,
                ),
            ],
        ),

        # 4. Renomeia os campos
        migrations.RenameField(
            model_name="gruporegraproduto",
            old_name="vinc_emp",
            new_name="empresa",
        ),

        migrations.RenameField(
            model_name="regraproduto",
            old_name="vinc_emp",
            new_name="empresa",
        ),

        # 5. Cria índice novo
        migrations.AddIndex(
            model_name="regraproduto",
            index=models.Index(
                fields=["empresa"],
                name="regras_prod_empresa_5a3cd9_idx",
            ),
        ),

        # 6. Recria constraints
        migrations.AddConstraint(
            model_name="gruporegraproduto",
            constraint=models.UniqueConstraint(
                fields=("empresa", "codigo"),
                name="unique_grupo_regra_empresa",
            ),
        ),

        migrations.AddConstraint(
            model_name="regraproduto",
            constraint=models.UniqueConstraint(
                fields=("codigo", "empresa"),
                name="unique_codigo_regra_por_empresa",
            ),
        ),

        migrations.AddConstraint(
            model_name="regraproduto",
            constraint=models.UniqueConstraint(
                fields=("cod_local", "empresa"),
                name="unique_cod_local_regra_empresa",
            ),
        ),
    ]

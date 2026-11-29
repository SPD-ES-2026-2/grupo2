-- Cópia do modelo físico, SOMENTE para criar bancos temporários nos testes.
-- Não é o banco real (esse é gerado pelo integrante 1).
CREATE TABLE participante (
    id_participante  INTEGER PRIMARY KEY AUTOINCREMENT,
    nome             VARCHAR(255) NOT NULL,
    documento        VARCHAR(30) NOT NULL
);
CREATE TABLE produto (
    id_produto   INTEGER PRIMARY KEY AUTOINCREMENT,
    nome_produto VARCHAR(100),
    gtin         VARCHAR(20),
    unidade      VARCHAR(20) NOT NULL
);
CREATE TABLE nota_fiscal (
    id_nota          INTEGER PRIMARY KEY AUTOINCREMENT,
    data_emissao     DATE NOT NULL,
    valor_total      FLOAT NOT NULL,
    id_vendedor      INT NOT NULL,
    id_comprador     INT NOT NULL,
    FOREIGN KEY (id_vendedor)  REFERENCES participante(id_participante),
    FOREIGN KEY (id_comprador) REFERENCES participante(id_participante)
);
CREATE TABLE item_nota (
    id_nota         INT NOT NULL,
    id_produto      INT NOT NULL,
    quantidade      VARCHAR(50) NOT NULL,
    valor_unitario  VARCHAR(50) NOT NULL,
    valor_total     FLOAT NOT NULL,
    PRIMARY KEY (id_nota, id_produto),
    FOREIGN KEY (id_nota)    REFERENCES nota_fiscal(id_nota),
    FOREIGN KEY (id_produto) REFERENCES produto(id_produto)
);
